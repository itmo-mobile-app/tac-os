import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";

const html = readFileSync(new URL("../../app/map/phone-position-live.html", import.meta.url), "utf8");
const script = html.match(/<script>([\s\S]*?)<\/script>/)[1];
const settle = () => new Promise(resolve => setImmediate(resolve));

function openPage(wakeLock) {
  const elements = {start: {}, stop: {disabled: true}, status: {}, compass: {hidden: true},
                    port: {}, awake: {checked: false}, awakeInfo: {hidden: true}};
  const listeners = {};
  const requests = [];
  const page = {now: 100_000, tick: null, fix: null, refresh: null, refreshCount: 0};
  const document = {
    hidden: false,
    addEventListener: (name, cb) => { listeners[name] = cb; },
    removeEventListener: name => { delete listeners[name]; },
    getElementById: id => elements[id],
  };
  const geolocation = {
    watchPosition: (cb, error) => { page.fix = cb; page.error = error; return 1; },
    getCurrentPosition: (cb, error, options) => {
      assert.equal(options.maximumAge, 0);
      page.refreshCount++;
      page.refresh = cb;
      page.refreshError = error;
    },
    clearWatch: () => { page.fix = null; },
  };
  const context = {
    document, window: document, navigator: {geolocation, wakeLock},
    Date: {now: () => page.now},
    AbortSignal: {timeout: () => undefined},
    setInterval: (cb, ms) => {
      const name = ms === 3000 ? "tick" : "compassTick";
      if (name === "compassTick") assert.equal(ms, 250);
      page[name] = cb;
      return name;
    },
    clearInterval: name => { if (name) page[name] = null; },
    location: {pathname: "/session", port: "41234"},
    fetch: (_path, options) => new Promise((resolve, reject) => {
      requests.push({body: JSON.parse(options.body), fail: reject,
        reply: status => resolve({status, ok: status >= 200 && status < 300})});
    }),
  };
  vm.runInNewContext(script, context);
  return Object.assign(page, {
    elements, requests, listeners, context,
    // An upright phone (beta 90) points its rear camera at alpha's compass complement.
    turn(alpha, overrides = {}) {
      listeners.deviceorientationabsolute({absolute: true, alpha, beta: 90, gamma: 0, ...overrides});
    },
    read(latitude) {
      page.fix({timestamp: page.now, coords: {latitude, longitude: 1, accuracy: 12}});
    },
    hide() { document.hidden = true; listeners.visibilitychange(); },
  });
}

test("keeping the screen on is opt-in and ends with the visible session", async () => {
  let acquired = 0, released = 0;
  const page = openPage({request: async type => {
    assert.equal(type, "screen");
    acquired++;
    return {addEventListener() {}, release: async () => { released++; }};
  }});
  assert.match(page.elements.port.textContent, /41234/);
  page.elements.start.onclick();
  assert.equal(acquired, 0);
  page.elements.awake.checked = true;
  await page.elements.awake.onchange();
  assert.equal(acquired, 1);
  page.hide();
  assert.equal(released, 1);
});

test("a late or unavailable wake lock does not resume or prevent sharing", async () => {
  let grant, released = false;
  const page = openPage({request: () => new Promise(resolve => { grant = resolve; })});
  page.elements.awake.checked = true;
  page.elements.start.onclick();
  page.elements.stop.onclick();
  grant({release: async () => { released = true; }});
  await settle();
  assert.equal(released, true);
  const unsupported = openPage();
  unsupported.elements.awake.checked = true;
  unsupported.elements.start.onclick();
  await settle();
  assert.equal(unsupported.elements.awake.checked, false);
  assert.equal(unsupported.elements.awakeInfo.hidden, false);
  assert.ok(unsupported.fix);
});

test("the heartbeat retries the latest fix on the existing watch", async () => {
  const page = openPage();
  page.elements.start.onclick();
  page.requests[0].reply(204);
  await settle();
  page.read(1);
  page.requests[1].fail(new Error("network disconnected"));
  await settle();
  assert.match(page.elements.status.textContent, /Reconnecting/);
  const watch = page.fix;
  page.now += 10;
  page.read(2);
  page.now += 10;
  page.read(3);
  assert.equal(page.requests.length, 2);
  page.tick();
  assert.equal(page.requests[2].body.latitude, 3);
  page.requests[2].reply(503);
  await settle();
  assert.equal(page.requests.length, 3);
  page.now += 3_000;
  page.tick();
  assert.equal(page.requests[3].body.ageMs, 3_000);
  page.requests[3].reply(204);
  await settle();
  assert.match(page.elements.status.textContent, /Sharing.*12 m/);
  assert.equal(page.fix, watch);
});

test("an expired fix is stripped of coordinates before retry", async () => {
  const page = openPage();
  page.elements.start.onclick();
  page.requests[0].reply(204);
  await settle();
  page.read(1);
  page.requests[1].fail(new Error("offline"));
  await settle();
  page.now += 30_000;
  page.tick();
  assert.equal(page.requests[2].body.status, "stale");
  assert.equal("latitude" in page.requests[2].body, false);
  assert.equal("longitude" in page.requests[2].body, false);
  page.requests[2].reply(204);
  await settle();
  assert.match(page.elements.status.textContent, /fresh reading/);
});

test("hiding the page during a retry cancels sharing until Start", async () => {
  const page = openPage();
  page.elements.start.onclick();
  page.requests[0].reply(429);
  await settle();
  page.tick();
  const oldWatch = page.fix;
  page.hide();
  assert.equal(page.requests[2].body.status, "stopped");
  page.requests[1].fail(new Error("offline"));
  await settle();
  oldWatch({timestamp: page.now, coords: {latitude: 1, longitude: 1, accuracy: 1}});
  assert.equal(page.requests.length, 3);
  assert.equal(page.fix, null);
  assert.equal(page.tick, null);
  assert.equal(page.elements.start.disabled, false);
  assert.match(page.elements.status.textContent, /stopped/);
});

test("a response for the old watch cannot cancel a new Start", async () => {
  const page = openPage();
  page.elements.start.onclick();
  page.elements.stop.onclick();
  page.elements.start.onclick();
  page.requests[0].reply(403);
  await settle();
  assert.deepEqual(page.requests.map(request => request.body.status), ["waiting", "stopped", "waiting"]);
  assert.equal(page.elements.start.disabled, true);
  page.requests[2].reply(404);
  await settle();
  assert.match(page.elements.status.textContent, /current phone link/);
  assert.equal(page.tick, null);
  assert.equal(page.fix, null);
});

test("the first watch timeout is retried without restarting sharing", async () => {
  const page = openPage();
  page.elements.start.onclick();
  page.requests[0].reply(204);
  await settle();
  page.now += 15_000;
  page.error({code: 3});
  assert.equal(page.requests[1].body.status, "stale");
  page.requests[1].reply(204);
  await settle();
  page.now += 6_000;
  page.tick();
  assert.equal(page.refreshCount, 0);
  page.requests[2].reply(204);
  await settle();
  page.now += 3_000;
  page.tick();
  assert.equal(page.refreshCount, 1);
  page.requests[3].reply(204);
  await settle();
  page.refresh({timestamp: page.now, coords: {latitude: 1, longitude: 1, accuracy: 5}});
  assert.equal(page.requests[4].body.status, "fix");
  page.requests[4].reply(204);
  await settle();
  assert.match(page.elements.status.textContent, /Sharing.*5 m/);
});

test("a quiet watch expires and only a new fix restores the sharing status", async () => {
  const page = openPage();
  page.elements.start.onclick();
  page.requests[0].reply(204);
  await settle();
  const original = page.now;
  page.read(1);
  page.requests[1].reply(204);
  await settle();
  page.now += 31_000;
  page.tick();
  assert.match(page.elements.status.textContent, /Waiting for a fresh reading/);
  assert.equal(page.refreshCount, 1);
  assert.equal(page.requests[2].body.status, "heartbeat");
  assert.equal("latitude" in page.requests[2].body, false);
  page.requests[2].reply(204);
  await settle();
  const coords = {latitude: 1, longitude: 1, accuracy: 3};
  page.refresh({timestamp: original, coords});
  assert.equal(page.requests.length, 3);
  assert.match(page.elements.status.textContent, /Waiting for a fresh reading/);
  page.now += 3_000;
  page.tick();
  assert.equal(page.refreshCount, 1);
  page.requests[3].reply(204);
  await settle();
  page.now += 3_000;
  page.tick();
  assert.equal(page.refreshCount, 2);
  page.refresh({timestamp: page.now, coords});
  page.requests[4].reply(204);
  await settle();
  assert.equal(page.requests[5].body.status, "fix");
  assert.equal(page.requests[5].body.ageMs, 0);
  page.requests[5].reply(204);
  await settle();
  assert.match(page.elements.status.textContent, /Sharing.*3 m/);
});

test("only one refresh runs before expiry and Stop invalidates its callbacks", async () => {
  const page = openPage();
  page.elements.start.onclick();
  page.requests[0].reply(204);
  await settle();
  page.read(1);
  page.requests[1].reply(204);
  await settle();
  page.now += 24_000;
  page.tick();
  assert.equal(page.refreshCount, 1);
  assert.match(page.elements.status.textContent, /Sharing/);
  page.requests[2].reply(204);
  await settle();
  page.now += 6_000;
  page.tick();
  assert.equal(page.refreshCount, 1);
  assert.match(page.elements.status.textContent, /Waiting for a fresh reading/);
  page.requests[3].reply(204);
  await settle();
  const oldTick = page.tick;
  page.elements.stop.onclick();
  page.elements.start.onclick();
  oldTick();
  page.refreshError({code: 1});
  page.requests[5].reply(204);
  await settle();
  assert.equal(page.requests.length, 6);
  assert.match(page.elements.status.textContent, /Waiting for location/);
  assert.equal(page.elements.stop.disabled, false);
});

test("reconnect requests a fresh fix from a stationary phone", async () => {
  const page = openPage();
  page.elements.start.onclick();
  page.requests[0].reply(204);
  await settle();
  page.read(1);
  page.requests[1].reply(204);
  await settle();
  page.tick();
  page.requests[2].fail(new Error("unplugged"));
  await settle();
  page.now += 32_000;
  page.tick();
  assert.equal(page.refreshCount, 0);
  page.requests[3].reply(204);
  await settle();
  assert.equal(page.refreshCount, 1);
  assert.equal(page.requests[3].body.status, "heartbeat");
  const fresh = {timestamp: page.now, coords: {latitude: 1, longitude: 1, accuracy: 3}};
  page.refresh(fresh);
  assert.equal(page.requests[4].body.ageMs, 0);
  assert.equal(page.requests[4].body.status, "fix");
  page.requests[4].reply(204);
  await settle();
  assert.match(page.elements.status.textContent, /Sharing.*3 m/);
});

test("a reconnect reading arriving after Stop is ignored", async () => {
  const page = openPage();
  page.elements.start.onclick();
  page.requests[0].fail(new Error("offline"));
  await settle();
  page.tick();
  page.requests[1].reply(204);
  await settle();
  const pendingReading = page.refresh;
  page.elements.stop.onclick();
  pendingReading({timestamp: page.now, coords: {latitude: 1, longitude: 1, accuracy: 3}});
  assert.deepEqual(page.requests.map(req => req.body.status), ["waiting", "waiting", "stopped"]);
});

test("the rear camera bearing follows the W3C rotation of the handset", () => {
  const azimuth = openPage().context.cameraAzimuth;
  const cases = [
    // [alpha, beta, gamma, bearing]: upright in portrait, the camera faces 360 - alpha.
    [0, 90, 0, 0], [90, 90, 0, 270], [270, 90, 0, 90], [30, 90, 0, 330],
    // Tilted up to 30 degrees forward or backward, the bearing is unchanged.
    [90, 70, 0, 270], [90, 110, 0, 270],
    // Upright, a turn about the handset's long axis (gamma) turns the camera too.
    [0, 90, 45, 315],
    // Landscape with a long edge up: the rear camera faces the horizon.
    [0, 0, -90, 90], [0, 0, 90, 270],
  ];
  for (const [alpha, beta, gamma, expected] of cases) {
    assert.equal(azimuth(alpha, beta, gamma), expected, `${alpha}/${beta}/${gamma}`);
  }
  // Flat screen up or down, or tilted more than 30 degrees: the camera has no horizontal bearing.
  for (const [alpha, beta, gamma] of [[0, 0, 0], [120, 180, 0], [0, 50, 0], [0, 130, 0], [0, 0, 20]]) {
    assert.equal(azimuth(alpha, beta, gamma), null, `${alpha}/${beta}/${gamma}`);
  }
});

test("only upright absolute readings accompany a live fix and expire independently", async () => {
  const page = openPage();
  assert.equal(page.listeners.deviceorientationabsolute, undefined);
  page.elements.start.onclick();
  page.requests[0].reply(204);
  await settle();
  for (const alpha of [null, NaN, -1, 360]) page.turn(alpha);
  page.turn(100, {absolute: false});
  page.turn(80, {beta: null});
  page.turn(60, {beta: 0});
  page.read(1);
  assert.equal("headingDeg" in page.requests[1].body, false);
  page.requests[1].reply(204);
  await settle();
  page.turn(90);
  page.now += 250;
  page.compassTick();
  assert.equal(page.elements.compass.textContent, "Compass 270°");
  assert.equal(page.requests[2].body.headingDeg, 270);
  assert.equal(page.requests[2].body.headingAgeMs, 250);
  assert.equal(page.requests[2].body.status, "heartbeat");
  page.requests[2].reply(204);
  await settle();
  page.now += 4750;
  page.compassTick();
  assert.match(page.elements.compass.textContent, /unavailable/);
  assert.equal("headingDeg" in page.requests[3].body, false);
  page.requests[3].reply(204);
  await settle();
  page.turn(0);
  page.read(2);
  assert.equal(page.requests[4].body.headingDeg, 0);
  page.requests[4].reply(204);
  await settle();
  page.turn(1);
  page.compassTick();
  assert.equal(page.requests.length, 5, "wraparound from 0 to 359 should not send a heartbeat");
  page.turn(2, {beta: 30});
  page.compassTick();
  assert.equal("headingDeg" in page.requests[5].body, false);
  page.hide();
  assert.equal(page.elements.compass.hidden, true);
  assert.equal(page.compassTick, null);
  assert.equal(page.listeners.deviceorientationabsolute, undefined);
  assert.equal(page.requests.at(-1).body.status, "stopped");
});

test("a slow or failed compass heartbeat neither blocks GPS nor changes USB retries", async () => {
  const page = openPage();
  page.elements.start.onclick();
  page.requests[0].reply(204);
  await settle();
  page.read(1);
  page.requests[1].reply(204);
  await settle();
  for (let angle = 0; angle <= 90; angle++) page.turn(angle);
  assert.equal(page.requests.length, 2);
  page.compassTick();
  page.turn(180);
  page.compassTick();
  assert.equal(page.requests.length, 3);
  page.now += 500;
  page.read(2);
  assert.equal(page.requests[3].body.latitude, 2);
  assert.equal(page.requests[3].body.headingDeg, 180);
  page.requests[2].fail(new Error("lost compass update"));
  page.requests[3].fail(new Error("USB disconnected"));
  await settle();
  page.turn(60);
  page.compassTick();
  assert.equal(page.requests.length, 4);
  page.tick();
  assert.equal(page.requests[4].body.latitude, 2);
  assert.equal(page.requests[4].body.headingDeg, 300);
  page.requests[4].reply(204);
  await settle();
  page.error({code: 3});
  page.compassTick();
  assert.match(page.elements.compass.textContent, /unavailable/);
  assert.equal(page.requests[5].body.status, "stale");
  assert.equal("headingDeg" in page.requests[5].body, false);
});
