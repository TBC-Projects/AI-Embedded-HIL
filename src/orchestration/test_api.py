"""Offline API tests using the real ADK runner with a fake model transport."""

import asyncio
import unittest
import io
import shutil
import zlib
import json
from uuid import uuid4
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient
from google.adk.models.llm_response import LlmResponse
from google.adk.models.google_llm import Gemini
from google.adk.models.registry import LLMRegistry
from google.genai import types
from google.genai.errors import ClientError

from src.orchestration.main import MODEL, TaskRequest, app, run_agent_loop
from src.orchestration import compiler as firmware_build
from src.orchestration.compiler import StageResult
from src.orchestration import qemu as firmware_qemu

MODEL_METHOD = "google.adk.models.google_llm.Gemini.generate_content_async"


def fake_model(*, try_invalid_artifacts=False):
    """Replace only Gemini's network call; ADK still discovers and runs the tools."""
    async def generate(model, llm_request, stream=False):
        results = [
            part.function_response
            for content in llm_request.contents
            for part in content.parts or []
            if part.function_response
        ]
        if try_invalid_artifacts:
            sequence = ["flash_before_build", "compile", "flash_wrong_id", "flash", "final"]
        else:
            sequence = ["compile", "flash", "final"]
        step = sequence[len(results)]
        if step == "compile":
            name, args = "compile_firmware", {}
        elif step in ("flash_before_build", "flash_wrong_id"):
            name, args = "flash_firmware", {"artifact_id": "not-a-built-artifact"}
        elif step == "flash":
            build = next(result.response for result in results if result.name == "compile_firmware")
            name, args = "flash_firmware", {"artifact_id": build["artifact_id"]}
        else:
            yield LlmResponse(content=types.Content(role="model", parts=[
                types.Part(text="Private reasoning must not appear in the API.", thought=True),
                types.Part(text="Compilation succeeded and flashing was simulated. No hardware was contacted."),
            ]))
            return
        yield LlmResponse(content=types.Content(role="model", parts=[
            types.Part(function_call=types.FunctionCall(name=name, args=args)),
        ]))
    return generate


def fake_file_model(operations):
    """Request real ADK file operations without contacting Gemini."""
    async def generate(model, llm_request, stream=False):
        assert set(llm_request.tools_dict) == {
            "ReadFile", "WriteFile", "EditFile", "list_directory", "compile_firmware", "run_qemu", "flash_firmware",
        }  # In particular, shell execution must not be offered to the model.
        # Count only this turn's tool results: a follow-up turn in the same run also
        # carries the earlier turns' results in its history.
        current_turn = []
        for content in llm_request.contents:
            if content.role == "user" and any(part.text for part in content.parts or []):
                current_turn = []          # a new user message starts a new turn
            current_turn.extend(part for part in content.parts or [] if part.function_response)
        results = [part.function_response for part in current_turn]
        if len(results) == len(operations):
            yield LlmResponse(content=types.Content(role="model", parts=[
                types.Part(text="File operations finished. Flashing is simulated."),
            ]))
            return
        name, args = operations[len(results)]
        if name in {"flash_firmware", "run_qemu"} and "artifact_id" not in args:
            args = {**args, "artifact_id": next(
                result.response["artifact_id"] for result in reversed(results)
                if result.name == "compile_firmware" and result.response["status"] == "success"
            )}
        yield LlmResponse(content=types.Content(role="model", parts=[
            types.Part(function_call=types.FunctionCall(name=name, args=args)),
        ]))
    return generate


class ApiTests(unittest.TestCase):
    def test_configured_model_resolves_to_direct_gemini(self):
        # Resolve without a network call; a models/ prefix breaks ADK routing.
        self.assertIsInstance(LLMRegistry.new_llm(MODEL), Gemini)

    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        root_patch = patch("src.orchestration.main.WORKSPACE_ROOT", self.root / "legacy-workspace")
        root_patch.start()
        self.addCleanup(root_patch.stop)
        data_patch = patch("src.orchestration.main.DATA_DIR", self.root / "data")
        data_patch.start()
        self.addCleanup(data_patch.stop)
        runs_patch = patch("src.orchestration.runs.RUNS_ROOT", self.root / "runs")
        runs_patch.start()
        self.addCleanup(runs_patch.stop)
        self.real_build = firmware_build.run

        def test_build(project):
            # Most tests focus on ADK plumbing; real compiler tests follow below.
            binary = project / "kernel.bin"
            binary.write_bytes(b"test binary")
            elf = project / "kernel.elf"
            elf.write_bytes(b"test ELF")
            return StageResult("build", True, "test build succeeded", artifacts={
                "elf": str(elf), "bin": str(binary), "length": binary.stat().st_size,
            })

        build_patch = patch("src.orchestration.main.firmware_build.run", side_effect=test_build)
        self.build_mock = build_patch.start()
        self.addCleanup(build_patch.stop)
        self.client = TestClient(app)
        # A dummy value passes our configuration check. Network calls are mocked.
        self.environment = patch.dict("os.environ", {"GOOGLE_API_KEY": "offline-test-key"})
        self.environment.start()
        self.addCleanup(self.environment.stop)
        # Every test works inside one named run, like a dashboard conversation.
        run = self.client.post("/chats", json={"creator": "Tester", "description": "api test"})
        self.assertEqual(run.status_code, 201, run.text)
        self.chat_id, self.run_name = run.json()["id"], run.json()["run_name"]
        self.workspace_root = self.root / "runs" / self.run_name / "workspace"

    TASK = "Compile the prepared firmware, flash it if the build succeeds, and tell me what happened."

    def submit(self):
        """A follow-up turn in this test's run: same files, same agent memory."""
        return self.client.post("/tasks", json={"task": self.TASK, "chat_id": self.chat_id})

    def submit_new_run(self, description="another run"):
        """A brand-new run: its own folder, files, and agent memory."""
        return self.client.post("/tasks", json={
            "task": self.TASK, "creator": "Tester", "description": description})

    def test_health(self):
        response = self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})

    def test_invalid_task(self):
        for body in ({}, {"task": ""}, {"task": "  "}, {"task": "x" * 10001}):
            self.assertEqual(self.client.post("/tasks", json=body).status_code, 422)

    def test_missing_key(self):
        with patch.dict("os.environ", {"GOOGLE_API_KEY": ""}):
            response = self.submit()
        self.assertEqual(response.status_code, 503)
        self.assertIn("GOOGLE_API_KEY", response.json()["detail"])

    def test_compile_then_flash_through_real_runner(self):
        with patch(MODEL_METHOD, fake_model()):
            response = self.submit()
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertTrue(data["simulated"])
        events = data["tool_events"]
        self.assertEqual([event["name"] for event in events], [
            "compile_firmware", "compile_firmware", "flash_firmware", "flash_firmware",
        ])
        artifact = events[1]["result"]["artifact_id"]
        self.assertEqual(events[2]["arguments"]["artifact_id"], artifact)
        self.assertEqual(events[3]["result"]["status"], "success")
        self.assertNotIn("Private reasoning", data["final_response"])

    def test_flash_rejects_unbuilt_and_wrong_artifacts(self):
        with patch(MODEL_METHOD, fake_model(try_invalid_artifacts=True)):
            response = self.submit()
        self.assertEqual(response.status_code, 200, response.text)
        results = [event["result"] for event in response.json()["tool_events"] if event["type"] == "tool_result"]
        self.assertEqual([result["status"] for result in results], ["error", "success", "error", "success"])
        self.assertEqual([result["simulated"] for result in results], [True, False, True, True])

    def test_new_run_gets_fresh_session_workspace_and_build(self):
        with patch(MODEL_METHOD, fake_model()):
            first, second = self.submit_new_run("first").json(), self.submit_new_run("second").json()
        self.assertNotEqual(first["session_id"], second["session_id"])
        self.assertNotEqual(first["workspace"], second["workspace"])   # each run has its own files
        self.assertNotEqual(first["tool_events"][1]["result"]["artifact_id"], second["tool_events"][1]["result"]["artifact_id"])

    def test_new_task_without_run_name_is_rejected(self):
        for body in ({"task": "Hi"}, {"task": "Hi", "creator": "Tester"}, {"task": "Hi", "description": "x"},
                     {"task": "Hi", "creator": "!!!", "description": "x"}):
            response = self.client.post("/tasks", json=body)
            self.assertEqual(response.status_code, 422, body)

    def test_provider_error_is_not_reported_as_success(self):
        async def broken_model(model, llm_request, stream=False):
            raise ConnectionError("Provider details must not be returned")
            yield  # Make this an async generator, like the actual model method.

        with patch(MODEL_METHOD, broken_model):
            response = self.submit()
        self.assertEqual(response.status_code, 502)
        self.assertNotIn("Provider details", response.text)

    def test_google_error_diagnostic_redacts_key(self):
        async def rejected_model(model, llm_request, stream=False):
            raise ClientError(400, {"error": {
                "code": 400,
                "status": "INVALID_ARGUMENT",
                "message": "API key not valid: offline-test-key",
            }})
            yield

        output = io.StringIO()
        with patch(MODEL_METHOD, rejected_model), redirect_stdout(output):
            response = self.submit()
        self.assertEqual(response.status_code, 502)
        self.assertIn('"google_http_code": 400', output.getvalue())
        self.assertIn("API key not valid: [REDACTED]", output.getvalue())
        self.assertNotIn("offline-test-key", output.getvalue())
        self.assertNotIn("offline-test-key", response.text)

    def test_real_files_persist_after_write_read_edit_and_simulated_build(self):
        operations = [
            ("WriteFile", {"path": "firmware/main.c", "content": "int main(void) { return 0; }\n"}),
            ("ReadFile", {"path": "firmware/main.c"}),
            ("EditFile", {"path": "firmware/main.c", "old_string": "return 0", "new_string": "return 1"}),
            ("ReadFile", {"path": "firmware/main.c"}),
            ("compile_firmware", {}),
            ("flash_firmware", {}),
        ]
        with patch(MODEL_METHOD, fake_file_model(operations)):
            response = self.submit()
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        workspace = Path(data["workspace"])
        self.assertEqual(workspace, self.workspace_root)
        self.assertEqual((workspace / "firmware/main.c").read_text(), "int main(void) { return 1; }\n")
        results = [event["result"] for event in data["tool_events"] if event["type"] == "tool_result"]
        self.assertEqual([result["status"] for result in results], ["ok", "ok", "ok", "ok", "success", "success"])
        self.assertIn("return 0", results[1]["content"])
        self.assertIn("return 1", results[3]["content"])

    def test_later_request_can_read_and_edit_existing_file(self):
        with patch(MODEL_METHOD, fake_file_model([
            ("WriteFile", {"path": "uart-hello/main.c", "content": "int main(void) { return 0; }\n"}),
        ])):
            first = self.submit()
        self.assertEqual(first.status_code, 200, first.text)
        with patch(MODEL_METHOD, fake_file_model([
            ("ReadFile", {"path": "uart-hello/main.c"}),
            ("EditFile", {"path": "uart-hello/main.c", "old_string": "return 0", "new_string": "return 1"}),
        ])):
            second = self.submit()
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(first.json()["session_id"], second.json()["session_id"])   # same run
        self.assertEqual(first.json()["workspace"], second.json()["workspace"])
        results = [event["result"] for event in second.json()["tool_events"] if event["type"] == "tool_result"]
        self.assertIn("return 0", results[0]["content"])
        self.assertEqual(results[1]["status"], "ok")
        self.assertIn("return 1", (self.workspace_root / "uart-hello/main.c").read_text())

    def test_file_tools_reject_paths_outside_shared_workspace(self):
        outside = self.workspace_root.parent / "outside.c"
        operations = [
            ("WriteFile", {"path": "../outside.c", "content": "must not be saved"}),
            ("WriteFile", {"path": str(outside), "content": "must not be saved"}),
        ]
        with patch(MODEL_METHOD, fake_file_model(operations)):
            response = self.submit()
        self.assertEqual(response.status_code, 200, response.text)
        results = [event["result"] for event in response.json()["tool_events"] if event["type"] == "tool_result"]
        self.assertTrue(all(result["status"] == "error" for result in results))
        self.assertFalse(outside.exists())

    def test_directory_listing_discovers_existing_source_for_model(self):
        project = self.workspace_root / "uart-hello" / "src"
        project.mkdir(parents=True)
        (project / "main.c").write_text("int main(void) { return 0; }\n")
        with patch(MODEL_METHOD, fake_file_model([
            ("list_directory", {}),
            ("list_directory", {"path": "uart-hello/src"}),
            ("ReadFile", {"path": "uart-hello/src/main.c"}),
        ])):
            response = self.submit()
        self.assertEqual(response.status_code, 200, response.text)
        results = [event["result"] for event in response.json()["tool_events"] if event["type"] == "tool_result"]
        self.assertEqual(results[0]["entries"], [{"name": "uart-hello", "path": "uart-hello", "type": "directory"}])
        self.assertEqual(results[1]["entries"], [{"name": "main.c", "path": "uart-hello/src/main.c", "type": "file"}])
        self.assertIn("return 0", results[2]["content"])

    def test_directory_listing_rejects_escape_links_missing_and_file_paths(self):
        self.workspace_root.mkdir(exist_ok=True)
        (self.workspace_root / "file.c").write_text("test")
        (self.workspace_root / "outside-link").symlink_to(self.workspace_root.parent, target_is_directory=True)
        operations = [("list_directory", {"path": path}) for path in (
            "..", str(self.workspace_root.parent), "outside-link", "missing", "file.c",
        )]
        with patch(MODEL_METHOD, fake_file_model(operations)):
            response = self.submit()
        self.assertEqual(response.status_code, 200, response.text)
        results = [event["result"] for event in response.json()["tool_events"] if event["type"] == "tool_result"]
        self.assertTrue(all(result["status"] == "error" for result in results))

    def test_directory_listing_handles_empty_and_truncated_directories(self):
        self.workspace_root.mkdir(exist_ok=True)
        with patch(MODEL_METHOD, fake_file_model([("list_directory", {})])):
            empty = self.submit().json()["tool_events"][1]["result"]
        self.assertEqual(empty["entries"], [])
        self.assertFalse(empty["truncated"])
        for index in range(201):
            (self.workspace_root / f"file-{index:03}.c").touch()
        with patch(MODEL_METHOD, fake_file_model([("list_directory", {})])):
            listing = self.submit().json()["tool_events"][1]["result"]
        self.assertEqual(len(listing["entries"]), 200)
        self.assertTrue(listing["truncated"])

    @unittest.skipUnless(shutil.which(firmware_build.CC) and shutil.which(firmware_build.OBJCOPY), "ARM toolchain not installed")
    def test_agent_writes_and_really_compiles_firmware(self):
        self.build_mock.side_effect = self.real_build
        operations = [
            ("WriteFile", {"path": "demo/src/main.c", "content": 'int main(void) { return 0; }\n'}),
            ("compile_firmware", {"project_dir": "demo"}),
            ("flash_firmware", {}),
        ]
        with patch(MODEL_METHOD, fake_file_model(operations)):
            response = self.submit()
        self.assertEqual(response.status_code, 200, response.text)
        results = [event["result"] for event in response.json()["tool_events"] if event["type"] == "tool_result"]
        build = results[1]
        self.assertEqual(build["status"], "success", build)
        self.assertFalse(build["simulated"])
        project = self.workspace_root / "demo"
        self.assertTrue((project / "kernel.elf").is_file())
        self.assertTrue((project / "build.log").is_file())
        binary = (project / "kernel.bin").read_bytes()
        self.assertEqual(build["artifacts"]["length"], len(binary))
        self.assertEqual(build["artifacts"]["crc32"], zlib.crc32(binary))
        self.assertEqual(results[2]["artifact_id"], build["artifact_id"])
        self.assertTrue(results[2]["simulated"])

    @unittest.skipUnless(shutil.which(firmware_build.CC) and shutil.which(firmware_build.OBJCOPY), "ARM toolchain not installed")
    def test_agent_receives_compiler_error_and_can_fix_it(self):
        self.build_mock.side_effect = self.real_build
        operations = [
            ("WriteFile", {"path": "demo/src/main.c", "content": "int main(void) { return 0 }\n"}),
            ("compile_firmware", {"project_dir": "demo"}),
            ("EditFile", {"path": "demo/src/main.c", "old_string": "return 0", "new_string": "return 0;"}),
            ("compile_firmware", {"project_dir": "demo"}),
        ]
        with patch(MODEL_METHOD, fake_file_model(operations)):
            response = self.submit()
        self.assertEqual(response.status_code, 200, response.text)
        builds = [event["result"] for event in response.json()["tool_events"] if event["type"] == "tool_result" and event["name"] == "compile_firmware"]
        self.assertEqual(builds[0]["status"], "error")
        self.assertEqual(builds[0]["blame"], "code")
        self.assertIn("src/main.c", builds[0]["feedback"])
        self.assertIsNone(builds[0]["artifact_id"])
        self.assertEqual(builds[1]["status"], "success", builds[1])

    def test_compile_rejects_project_path_outside_workspace(self):
        with patch(MODEL_METHOD, fake_file_model([("compile_firmware", {"project_dir": ".."})])):
            response = self.submit()
        result = response.json()["tool_events"][1]["result"]
        self.assertEqual(result["status"], "error")
        self.build_mock.assert_not_called()

    def test_missing_compiler_returns_rig_failure(self):
        self.build_mock.side_effect = self.real_build
        operations = [
            ("WriteFile", {"path": "src/main.c", "content": "int main(void) { return 0; }"}),
            ("compile_firmware", {}),
        ]
        with patch.object(firmware_build, "CC", "missing-arm-compiler-for-test"), patch(MODEL_METHOD, fake_file_model(operations)):
            response = self.submit()
        result = response.json()["tool_events"][3]["result"]
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["blame"], "rig")
        self.assertIsNone(result["artifact_id"])

    @unittest.skipUnless(shutil.which(firmware_build.CC), "ARM compiler not installed")
    def test_missing_objcopy_returns_rig_failure(self):
        self.build_mock.side_effect = self.real_build
        operations = [
            ("WriteFile", {"path": "src/main.c", "content": "int main(void) { return 0; }"}),
            ("compile_firmware", {}),
        ]
        with patch.object(firmware_build, "OBJCOPY", "missing-arm-objcopy-for-test"), patch(MODEL_METHOD, fake_file_model(operations)):
            response = self.submit()
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()["tool_events"][3]["result"]
        self.assertEqual(result["status"], "error")
        self.assertEqual(result["blame"], "rig")

    def test_failed_rebuild_invalidates_previous_artifact(self):
        self.build_mock.side_effect = [
            StageResult("build", True, "built", artifacts={"elf": "kernel.elf", "bin": "kernel.bin"}),
            StageResult("build", False, "compile failed", feedback="syntax error"),
        ]
        operations = [("compile_firmware", {}), ("compile_firmware", {}), ("flash_firmware", {})]
        with patch(MODEL_METHOD, fake_file_model(operations)):
            response = self.submit()
        self.assertEqual(response.status_code, 200, response.text)
        results = [event["result"] for event in response.json()["tool_events"] if event["type"] == "tool_result"]
        self.assertEqual([result["status"] for result in results], ["success", "error", "error"])

    @unittest.skipUnless(
        shutil.which(firmware_build.CC) and shutil.which(firmware_build.OBJCOPY)
        and shutil.which(firmware_qemu.QEMU), "ARM toolchain and QEMU not installed",
    )
    def test_qemu_output_reaches_model_after_real_build(self):
        self.build_mock.side_effect = self.real_build
        transport = fake_file_model([
            ("WriteFile", {"path": "hello/src/main.c", "content": '#include "hil.h"\nint main(void) { hil_puts("Hello from firmware\\n"); return 0; }\n'}),
            ("compile_firmware", {"project_dir": "hello"}),
            ("run_qemu", {}),
        ])

        async def inspect_model(model, llm_request, stream=False):
            for content in llm_request.contents:
                for part in content.parts or []:
                    response = part.function_response
                    if response and response.name == "run_qemu":
                        self.assertIn("Hello from firmware", response.response["uart_output"])
                        self.assertEqual(response.response["execution_status"], "observation_complete")
            async for result in transport(model, llm_request, stream):
                yield result

        with patch(MODEL_METHOD, inspect_model):
            response = self.submit()
        self.assertEqual(response.status_code, 200, response.text)
        observation = response.json()["tool_events"][-1]["result"]
        self.assertEqual(observation["stopped_by"], "observation_limit")
        self.assertEqual(observation["uart_output"].count("HIL:BOOT"), 1)
        self.assertEqual(observation["uart_output"].count("HIL:DONE"), 1)
        self.assertEqual(observation["qemu_errors"], "")

    def test_qemu_rejects_unknown_artifact_without_starting_process(self):
        with patch("src.orchestration.main.firmware_qemu.observe") as observe, patch(
            MODEL_METHOD, fake_file_model([("run_qemu", {"artifact_id": "unknown"})]),
        ):
            response = self.submit()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["tool_events"][1]["result"]["execution_status"], "invalid_request")
        observe.assert_not_called()

    def test_stream_delivers_logs_qemu_capture_and_final_answer(self):
        run_id = str(uuid4())
        with patch(MODEL_METHOD, fake_file_model([
            ("compile_firmware", {}), ("run_qemu", {}),
        ])), patch("src.orchestration.main.firmware_qemu.observe", new=AsyncMock(return_value={
            "execution_status": "observation_complete", "uart_output": "HIL:BOOT\nHello\nHIL:DONE\n",
            "qemu_errors": "", "stopped_by": "observation_limit",
        })):
            response = self.client.post(f"/tasks/stream?run_id={run_id}", json={"task": "Compile and observe", "chat_id": self.chat_id})
        self.assertEqual(response.status_code, 200, response.text)
        events = [json.loads(line) for line in response.text.splitlines()]
        self.assertTrue(all(event["run_id"] == run_id for event in events))
        self.assertTrue(all(event["type"] in {"log", "final"} for event in events))
        uart = next(event for event in events if event.get("source") == "QEMU UART")
        self.assertIn("Hello", uart["details"])
        self.assertEqual(events[-1]["type"], "final")
        self.assertNotIn("Private reasoning", response.text)


class ProgressTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root_patch = patch("src.orchestration.main.WORKSPACE_ROOT", Path(temporary.name))
        root_patch.start()
        self.addCleanup(root_patch.stop)
        data_patch = patch("src.orchestration.main.DATA_DIR", Path(temporary.name) / "data")
        data_patch.start()
        self.addCleanup(data_patch.stop)

    async def test_waiting_logs_model_turns_and_cleans_up(self):
        transport = fake_model()

        async def slow_model(model, llm_request, stream=False):
            await asyncio.sleep(0.04)
            async for response in transport(model, llm_request, stream):
                yield response

        output = io.StringIO()
        with patch(MODEL_METHOD, slow_model), patch(
            "src.orchestration.main.PROGRESS_INTERVAL_SECONDS", 0.01,
        ), redirect_stdout(output):
            result = await run_agent_loop(TaskRequest(task="Compile and flash"))

        text = output.getvalue()
        self.assertIn("Creating saved conversation session", text)
        self.assertIn("Still active; current stage: waiting for Gemini response #1", text)
        self.assertIn("Received Gemini response for model call #3", text)
        self.assertIn("Agent run completed", text)
        self.assertIn("Runner closed; waiting updates stopped", text)
        self.assertNotIn("Private reasoning", text)
        self.assertTrue(result["simulated"])
        self.assertFalse(any(
            task.get_name().startswith("firmware-progress-")
            for task in asyncio.all_tasks()
        ))

    async def test_failure_stops_waiting_updates(self):
        async def broken_model(model, llm_request, stream=False):
            await asyncio.sleep(0.04)
            raise ConnectionError("offline failure")
            yield

        output = io.StringIO()
        with patch(MODEL_METHOD, broken_model), patch(
            "src.orchestration.main.PROGRESS_INTERVAL_SECONDS", 0.01,
        ), redirect_stdout(output):
            with self.assertRaises(ConnectionError):
                await run_agent_loop(TaskRequest(task="Compile and flash"))

        self.assertIn("failed during: waiting for Gemini response #1", output.getvalue())
        self.assertIn("Runner closed; waiting updates stopped", output.getvalue())
        self.assertFalse(any(
            task.get_name().startswith("firmware-progress-")
            for task in asyncio.all_tasks()
        ))
