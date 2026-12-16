package tacc

import java.io.File
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertIs
import kotlin.test.assertTrue

/**
 * Observation/Target data helpers (#127, #132): signatures, type errors and lowering onto the
 * existing CALL_RUNTIME. Their execution is covered by the tacc -> tacvm E2E in tests/data-tc.
 */
class DataHelpersTest {
    private fun rejects(source: String, message: String) {
        val e = compileError(source)
        assertIs<SemanticError>(e)
        assertEquals(message, e.message)
    }

    private fun inMain(body: String) = "fun main() {\n$body\n}"

    // ---- Positive ----

    private val observationFragment = """
        fun observation(observerId: String, team: String, latitude: Float, longitude: Float,
                        confidence: Float, timestamp: Int): String {
            let result = "{\"observerId\":";
            result = text.concat(result, json.quote(observerId));
            result = text.concat(result, ",\"team\":");
            result = text.concat(result, json.quote(team));
            result = text.concat(result, ",\"latitude\":");
            result = text.concat(result, text.fromFloat(latitude));
            result = text.concat(result, ",\"longitude\":");
            result = text.concat(result, text.fromFloat(longitude));
            result = text.concat(result, ",\"confidence\":");
            result = text.concat(result, text.fromFloat(confidence));
            result = text.concat(result, ",\"timestamp\":");
            result = text.concat(result, text.fromInt(timestamp));
            return text.concat(result, "}");
        }

        fun main() {
            const reply = vision.recognize();
            const bbox = vision.bbox(reply);
            if (bbox != "") {
                const distance = 1.7 / (json.getFloat(bbox, "h") * 0.79);
                runtime.log(observation("device-1", vision.teamColor(reply), distance / 6371000.0, 0.0,
                    0.9 / (1.0 + distance / 25.0), 1800000000100));
            }
            time.sleep(1000);
        }
    """.trimIndent()

    @Test
    fun observationFragmentCompilesToRuntimeCalls() {
        val module = Module.read(compile(observationFragment))
        val calls = module.functions.flatMap { fn -> disassemble(module, fn.name) }
            .filter { "CALL_RUNTIME" in it }
            .map { it.substringAfter("CALL_RUNTIME ") }
            .toSet()
        assertEquals(
            setOf(
                "vision.recognize, 0", "vision.bbox, 1", "vision.teamColor, 1", "time.sleep, 1",
                "json.getFloat, 2", "json.quote, 1", "text.concat, 2",
                "text.fromInt, 1", "text.fromFloat, 1", "runtime.log, 1",
            ),
            calls,
        )
    }

    @Test
    fun targetFragmentExtractsSixFields() {
        val bytes = compile(
            """
            fun main() {
                const payload = "{\"targetId\":\"phone-A:1800000000100\",\"team\":\"red\",\"latitude\":59.9505,\"longitude\":30.311,\"probability\":0.85,\"lastSeenAt\":1800000000100}";
                const targetId: String = json.getString(payload, "targetId");
                const team: String = json.getString(payload, "team");
                const latitude: Float = json.getFloat(payload, "latitude");
                const longitude: Float = json.getFloat(payload, "longitude");
                const probability: Float = json.getFloat(payload, "probability");
                const lastSeenAt: Int = json.getInt(payload, "lastSeenAt");
                const x = (longitude - 30.308) / (30.314 - 30.308) * 960.0;
                runtime.log(text.concat(targetId, text.fromFloat(x)));
                runtime.log(team);
                runtime.log(text.fromInt(lastSeenAt));
                if (probability > 0.5) { runtime.log(text.fromFloat(latitude)); }
            }
            """.trimIndent(),
        )
        assertEquals(2, bytes[4].toInt(), "a Float result selects format v2")
    }

    @Test
    fun helperResultsAreUsableInExpressionsAndArgumentsEvaluateLeftToRight() {
        val module = Module.read(
            compile(inMain("runtime.log(text.concat(text.fromInt(1), text.fromInt(2)));")),
        )
        assertEquals(
            listOf(
                "0 PUSH_CONST 1", "3 CALL_RUNTIME text.fromInt, 1",
                "7 PUSH_CONST 2", "10 CALL_RUNTIME text.fromInt, 1",
                "14 CALL_RUNTIME text.concat, 2", "18 CALL_RUNTIME runtime.log, 1",
                "22 POP", "23 PUSH_CONST 0", "26 RET",
            ),
            disassemble(module, "main"),
        )
    }

    @Test
    fun stringOnlyHelpersKeepFormatV1() {
        val bytes = compile(inMain("runtime.log(text.concat(\"a\", text.fromInt(json.getInt(\"{}\", \"k\"))));"))
        assertEquals(1, bytes[4].toInt())
    }

    @Test
    fun recoverableValidationCompilesWithExistingAbi() {
        val module = Module.read(compile(inMain("""
            const payload = "{\"targetId\":\"phone-A:1\",\"team\":\"blue\",\"latitude\":0,\"longitude\":0,\"probability\":0.9,\"lastSeenAt\":1}";
            if (json.validateTarget(payload) == 1) { runtime.log("good"); }
            if (json.validateObservation(payload, 0) == 0) { runtime.log("not observation"); }
        """.trimIndent())))
        val calls = module.functions.flatMap { fn -> disassemble(module, fn.name) }
        assertTrue(calls.any { it.contains("CALL_RUNTIME json.validateTarget, 1") })
        assertTrue(calls.any { it.contains("CALL_RUNTIME json.validateObservation, 2") })
        rejects(inMain("let s = json.validateTarget(1);"),
            "argument 1 of 'json.validateTarget' must be String, found Int")
        rejects(inMain("let s = json.validateObservation(\"{}\", \"1\");"),
            "argument 2 of 'json.validateObservation' must be Int, found String")
    }

    @Test
    fun configuredRuntimeCallsCompileWithExistingAbi() {
        val module = Module.read(compile(inMain("""
            const config: String = runtime.launchConfig();
            const update: String = runtime.pollHostUpdate();
            const sent: Int = runtime.sendHostAction("settings");
            const queued: Int = runtime.sendHostActionWait("settings", 30);
            const enabled: Int = window.enablePointerEvents();
            const editing: Int = window.setTextInput(true);
            const status: Int = runtime.ipc_poll(25);
            if (status == 1) { runtime.log(runtime.ipc_message()); }
            runtime.log(config);
        """.trimIndent())))
        val calls = module.functions.flatMap { fn -> disassemble(module, fn.name) }
        assertTrue(calls.any { it.contains("CALL_RUNTIME runtime.launchConfig, 0") })
        assertTrue(calls.any { it.contains("CALL_RUNTIME runtime.pollHostUpdate, 0") })
        assertTrue(calls.any { it.contains("CALL_RUNTIME runtime.sendHostAction, 1") })
        assertTrue(calls.any { it.contains("CALL_RUNTIME runtime.sendHostActionWait, 2") })
        assertTrue(calls.any { it.contains("CALL_RUNTIME window.enablePointerEvents, 0") })
        assertTrue(calls.any { it.contains("CALL_RUNTIME window.setTextInput, 1") })
        rejects(inMain("window.setTextInput(1);"),
            "argument 1 of 'window.setTextInput' must be Bool, found Int")
        rejects(inMain("runtime.sendHostAction(1);"),
            "argument 1 of 'runtime.sendHostAction' must be String, found Int")
        assertTrue(calls.any { it.contains("CALL_RUNTIME runtime.ipc_poll, 1") })
        assertTrue(calls.any { it.contains("CALL_RUNTIME runtime.ipc_message, 0") })
        rejects(inMain("runtime.ipc_poll(1.0);"),
            "argument 1 of 'runtime.ipc_poll' must be Int, found Float")
        rejects(inMain("runtime.ipc_message(1);"),
            "'runtime.ipc_message' expects 0 argument(s), found 1")
    }

    // ---- Negative ----

    @Test
    fun wrongArityIsRejected() {
        rejects(inMain("let n = json.arrayLength();"), "'json.arrayLength' expects 1 argument(s), found 0")
        rejects(inMain("let s = text.concat(\"a\");"), "'text.concat' expects 2 argument(s), found 1")
        rejects(inMain("let s = vision.bbox();"), "'vision.bbox' expects 1 argument(s), found 0")
        rejects(inMain("let n = time.sleep(1.0);"), "argument 1 of 'time.sleep' must be Int, found Float")
    }

    @Test
    fun wrongArgumentTypesAreRejected() {
        rejects(inMain("let s = json.hasKey(\"{}\", 1);"), "argument 2 of 'json.hasKey' must be String, found Int")
        rejects(inMain("let s = json.arrayObject(\"[]\", 0.0);"), "argument 2 of 'json.arrayObject' must be Int, found Float")
        rejects(inMain("let s = json.getInt(\"{}\", 1);"), "argument 2 of 'json.getInt' must be String, found Int")
        rejects(inMain("let s = text.fromFloat(1);"), "argument 1 of 'text.fromFloat' must be Float, found Int")
        rejects(inMain("let s = text.fromInt(1.5);"), "argument 1 of 'text.fromInt' must be Int, found Float")
        rejects(inMain("let s = json.quote(true);"), "argument 1 of 'json.quote' must be String, found Bool")
    }

    @Test
    fun resultTypesAreStatic() {
        rejects(inMain("let x: Int = json.hasKey(\"{}\", \"k\");"), "cannot initialize 'x' of type Int with a value of type Bool")
        rejects(inMain("let x: Int = json.getFloat(\"{}\", \"k\");"), "cannot initialize 'x' of type Int with a value of type Float")
        rejects(
            inMain("let x = json.getFloat(\"{}\", \"k\") + 1;"),
            "operator '+' requires matching Int or Float operands, found Float and Int",
        )
        rejects(inMain("let x = json.getInt(\"{}\", \"k\") == \"17\";"), "operator '==' requires operands of the same type, found Int and String")
    }

    @Test
    fun stringPlusRemainsAnError() =
        rejects(inMain("let s = \"a\" + \"b\";"), "operator '+' requires matching Int or Float operands, found String and String")

    @Test
    fun unknownHelpersAreRejected() {
        rejects(inMain("let s = json.parse(\"{}\");"), "unknown Runtime function 'json.parse'")
        rejects(inMain("let s = text.fromBool(true);"), "unknown Runtime function 'text.fromBool'")
    }

    @Test
    fun syntaxIsUnchanged() {
        assertIs<ParseError>(compileError(inMain("let s = json.a.b(\"{}\");")))
        assertIs<CompileError>(compileError(inMain("let s = json.getInt(\"{}\")[0];")))
    }

    // #144: compile production and supported example sources.
    @Test
    fun repositoryTcSourcesCompile() {
        val root = File("..").canonicalFile
        val sources = listOf("app", "docs/examples", "tests")
            .map { File(root, it) }
            .flatMap { dir -> dir.walkTopDown().filter { it.isFile && it.extension == "tc" }.toList() }
            .filterNot { it.path.contains("${File.separator}negative${File.separator}") }
        assertTrue(sources.any { it.path.endsWith("app/analyzer/tc/observation.tc") }, "Analyzer source not found")
        assertTrue(sources.any { it.path.endsWith("app/map/tc/map.tc") }, "Windowed Map source not found")
        val brokerTemplate = File(root, "tests/broker/map.tc").canonicalFile
        assertTrue(brokerTemplate.isFile, "Broker source template is missing")
        for (source in sources) {
            // The real Broker E2E injects an ephemeral port before compilation.
            // Use a valid fixture port here, rather than hiding this source.
            val program = if (source.canonicalFile == brokerTemplate) {
                val template = source.readText()
                assertTrue(template.contains("BROKER_PORT"), "Broker port placeholder is missing")
                template.replace("BROKER_PORT", "5000")
            } else {
                source.readText()
            }
            try {
                compile(program)
            } catch (e: CompileError) {
                throw AssertionError("${source.relativeTo(root)}:${e.line}: ${e.message}", e)
            }
        }
    }
}
