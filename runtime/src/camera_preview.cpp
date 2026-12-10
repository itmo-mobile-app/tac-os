#include "camera_preview.hpp"

#include <iostream>

#ifdef TACOS_GSTREAMER_PREVIEW
#include "window_manager_client.hpp"
#include <atomic>
#include <chrono>
#include <cstdlib>
#include <filesystem>
#include <gst/gst.h>
#include <gst/video/videooverlay.h>
#include <limits>
#include <memory>
#include <string_view>
#endif

namespace tacos::runtime::detail {
namespace {

int fail(const std::string& reason) {
    std::cerr << "camera.preview: " << reason << '\n';
    return -1;
}

#ifdef TACOS_GSTREAMER_PREVIEW
int display_until_closed(Runtime& runtime, GstBus* bus, bool test_pattern, const std::atomic_uint& frames) {
    using namespace std::chrono;
    auto deadline = steady_clock::now() + seconds(5);
    unsigned last = 0;
    const auto events = static_cast<GstMessageType>(GST_MESSAGE_ERROR | GST_MESSAGE_EOS);
    for (;;) {
        if (runtime.wm_close_received(0)) return 0;
        GstMessage* raw = gst_bus_timed_pop_filtered(bus, 40 * GST_MSECOND, events);
        std::unique_ptr<GstMessage, decltype(&gst_message_unref)> message(raw, gst_message_unref);
        if (message) {
            if (GST_MESSAGE_TYPE(raw) == GST_MESSAGE_ERROR) {
                if (runtime.wm_close_received(100)) return 0;
                GError* error = nullptr;
                gst_message_parse_error(raw, &error, nullptr);
                const int result = fail(error->message);
                g_error_free(error);
                return result;
            }
            if (GST_MESSAGE_TYPE(raw) == GST_MESSAGE_EOS) {
                return test_pattern ? 0 : fail("camera stream ended");
            }
        }
        const unsigned current = frames.load(std::memory_order_relaxed);
        if (current != last) {
            last = current;
            deadline = steady_clock::now() + seconds(5);
        } else if (steady_clock::now() >= deadline) {
            return fail("no video frames received for five seconds");
        }
    }
}

int show_on_surface(Runtime& runtime, GstElement* pipeline, bool test_pattern, std::int64_t& lease,
                    std::atomic_uint& frames) {
    if (runtime.wm_close_received(0)) return 0;
    nlohmann::json reply;
    try {
        reply = send_window_manager_request(runtime.wm_socket_path(),
            {{"command", "PREVIEW_SURFACE"}, {"window_id", "map"}});
    } catch (const WmMissingWindow&) {
        if (runtime.wm_close_received(100)) return 0;
        throw;
    }
    const auto token = reply.find("preview_lease");
    if (token == reply.end() || !token->is_number_unsigned() || *token == 0 ||
        token->get<std::uint64_t>() > std::numeric_limits<std::int64_t>::max()) {
        // A broken reply cannot be acknowledged. Dropping the owning subscription
        // allows WM to recover the surface without exposing it to the video sink.
        runtime.disconnect_wm_events();
        return fail("invalid preview lease in WM response");
    }
    lease = token->get<std::int64_t>();
    const auto handle = reply.find("x11_window");
    if (handle == reply.end() || !handle->is_number_unsigned() || *handle == 0 ||
        handle->get<std::uint64_t>() > std::numeric_limits<std::uint32_t>::max()) {
        return fail("invalid X11 window handle in WM response");
    }
    GstElement* display = gst_bin_get_by_name(GST_BIN(pipeline), "display");
    gst_video_overlay_set_window_handle(GST_VIDEO_OVERLAY(display), handle->get<std::uint32_t>());
    gst_video_overlay_handle_events(GST_VIDEO_OVERLAY(display), FALSE);
    // A loopback node can outlive its USB producer without posting EOS.
    GstPad* pad = gst_element_get_static_pad(display, "sink");
    gst_pad_add_probe(pad, GST_PAD_PROBE_TYPE_BUFFER, [](GstPad*, GstPadProbeInfo*, gpointer counter) {
        static_cast<std::atomic_uint*>(counter)->fetch_add(1, std::memory_order_relaxed);
        return GST_PAD_PROBE_OK;
    }, &frames, nullptr);
    gst_object_unref(pad);
    gst_object_unref(display);
    std::unique_ptr<GstBus, decltype(&gst_object_unref)> bus(gst_element_get_bus(pipeline),
                                                            gst_object_unref);
    gst_element_set_state(pipeline, GST_STATE_PLAYING);
    return display_until_closed(runtime, bus.get(), test_pattern, frames);
}
#endif

} // namespace

int camera_preview(Runtime& runtime, const std::string& source) {
    if (source.empty()) return fail("set cameraPreviewSource in the host launch configuration");
    if (!runtime.is_wm_window_open()) return fail("create and show a WM window first");
#ifndef TACOS_GSTREAMER_PREVIEW
    return fail("Runtime was built without GStreamer preview support");
#else
    const bool test_pattern = source == "test-pattern";
    std::string device;
    if (!test_pattern) {
        std::error_code error;
        const auto path = std::filesystem::canonical(source, error);
        const std::string name = path.filename().string();
        if (error || path.parent_path() != "/dev" || name.compare(0, 5, "video") != 0 ||
            name.size() <= 5 || name.find_first_not_of("0123456789", 5) != std::string::npos ||
            !std::filesystem::is_character_file(path, error)) {
            return fail("select the phone's existing /dev/videoN capture node");
        }
        device = path.string();
    }
    const char* display_env = std::getenv("DISPLAY");
    const std::string_view display_name(display_env ? display_env : "");
    if (display_name.empty() || (display_name.front() != ':' &&
        display_name.rfind("unix:", 0) != 0 && display_name.rfind("unix/:", 0) != 0)) {
        return fail("a local X11 or XWayland desktop is required");
    }

    GError* error = nullptr;
    if (!gst_init_check(nullptr, nullptr, &error)) {
        const int status = fail(error->message);
        g_error_free(error);
        return status;
    }
    if (test_pattern) std::cerr << "camera.preview: TEST MODE, 90 generated frames\n";
    std::string description = test_pattern
        ? "videotestsrc is-live=true num-buffers=90 pattern=ball ! video/x-raw,width=1280,height=720"
        : "v4l2src name=capture io-mode=mmap ! decodebin";
    description += " ! videoconvert ! videoscale ! ximagesink name=display force-aspect-ratio=true";
    GstElement* pipeline = gst_parse_launch(description.c_str(), &error);
    if (error) {
        const int status = fail(error->message);
        g_error_free(error);
        if (pipeline) gst_object_unref(pipeline);
        return status;
    }
    if (!test_pattern) {
        GstElement* capture = gst_bin_get_by_name(GST_BIN(pipeline), "capture");
        g_object_set(capture, "device", device.c_str(), nullptr);
        gst_object_unref(capture);
    }
    int status;
    std::int64_t lease = 0;
    std::atomic_uint frames{0}; // Kept alive until all pipeline callbacks stop.
    try {
        status = show_on_surface(runtime, pipeline, test_pattern, lease, frames);
    } catch (const RuntimeError& wm_error) {
        status = fail(wm_error.what());
    }
    gst_element_set_state(pipeline, GST_STATE_NULL);
    gst_object_unref(pipeline);
    if (lease != 0) {
        // WM can destroy a natively closed window after the sink has stopped using it.
        try {
            send_window_manager_request(runtime.wm_socket_path(),
                {{"command", "RELEASE_PREVIEW"}, {"window_id", "map"}, {"preview_lease", lease}});
        } catch (const RuntimeError& wm_error) {
            return fail(wm_error.what());
        }
    }
    return status;
#endif
}

} // namespace tacos::runtime::detail
