"""Shared run history: names, run folders, continuing on another computer, git push and merge.

Model calls are faked; git tests use a throwaway local "GitHub" (a bare repository).
"""
import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient
from google.adk.models.llm_response import LlmResponse
from google.genai import types

from . import main
from . import runs
from .test_api import MODEL_METHOD, fake_file_model

PACIFIC = timezone(timedelta(hours=-8))


def reply(text):
    async def generate(model, llm_request, stream=False):
        yield LlmResponse(content=types.Content(role='model', parts=[types.Part(text=text)]))
    return generate


def folder_hash(folder: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(folder.rglob('*')):
        digest.update(str(path.relative_to(folder)).encode())
        if path.is_file():
            digest.update(path.read_bytes())
    return digest.hexdigest()


class NamingTests(unittest.TestCase):
    def test_run_name_format(self):
        when = datetime(2026, 11, 30, 14, 5, tzinfo=PACIFIC)
        self.assertEqual(runs.run_name('Adelin', 'Distributed System!', when),
                         'adelin_20261130-1405_distributed-system')
        self.assertEqual(runs.run_name('Adelin Kim', 'uart  hello', when),
                         'adelin-kim_20261130-1405_uart-hello')

    def test_bad_names_and_descriptions_are_rejected(self):
        when = datetime(2026, 11, 30, 14, 5, tzinfo=PACIFIC)
        for creator, description in [('', 'x'), ('!!!', 'x'), ('a' * 31, 'x'), ('ben', ''),
                                     ('ben', '???'), ('ben', 'one two three four five six seven')]:
            with self.assertRaises(runs.RunError, msg=(creator, description)):
                runs.run_name(creator, description, when)

    def test_same_minute_gets_a_unique_folder(self):
        with TemporaryDirectory() as root:
            when = datetime(2026, 11, 30, 14, 5, tzinfo=PACIFIC)
            first = runs.create_run('ben', 'uart', chat_id='a', model='m', root=Path(root), when=when)
            second = runs.create_run('ben', 'uart', chat_id='b', model='m', root=Path(root), when=when)
            self.assertEqual(first['run_id'], 'ben_20261130-1405_uart')
            self.assertEqual(second['run_id'], 'ben_20261130-1405_uart-2')

    def test_run_dir_rejects_paths(self):
        with TemporaryDirectory() as root:
            for name in ('..', '../x', 'a/b', '', 'Upper'):
                with self.assertRaises(runs.RunError):
                    runs.run_dir(name, Path(root))


class RunsTestCase(unittest.TestCase):
    """Shared setup: a temporary runs/ folder and a fake 'computer' (its own chat database)."""

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.use_computer('computer-a')
        runs_patch = patch.object(runs, 'RUNS_ROOT', self.root / 'repo' / 'runs')
        runs_patch.start()
        self.addCleanup(runs_patch.stop)
        env = patch.dict('os.environ', {'GOOGLE_API_KEY': 'offline-runs-key'})
        env.start()
        self.addCleanup(env.stop)
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)

    def use_computer(self, name):
        """Switch to another computer: its own local chat database, same pulled runs/ folder."""
        for attribute, value in [('DATA_DIR', self.root / name / 'data'), ('chat_store', None),
                                 ('WORKSPACE_ROOT', self.root / name / 'workspace')]:
            patched = patch.object(main, attribute, value)
            patched.start()
            self.addCleanup(patched.stop)

    def start_run(self, creator='Adelin', description='distributed system'):
        response = self.client.post('/chats', json={'creator': creator, 'description': description})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def send(self, chat_id, text, model):
        with patch(MODEL_METHOD, model):
            return self.client.post('/tasks', json={'task': text, 'chat_id': chat_id})



class RunFolderTests(RunsTestCase):
    """The backend writes everything about a run into runs/<run_id>/."""

    def test_new_run_requires_name_and_description(self):
        for body in ({}, {'creator': 'Adelin'}, {'description': 'x'}, {'creator': '', 'description': 'x'},
                     {'creator': '!!', 'description': 'x'}, {'creator': 'adelin', 'description': '?'}):
            self.assertEqual(self.client.post('/chats', json=body).status_code, 422, body)

    def test_chat_list_includes_run_status_for_the_sidebar(self):
        chat = self.start_run()
        listed = {item['id']: item for item in self.client.get('/chats').json()['chats']}
        summary = listed[chat['id']]['run']
        self.assertEqual(summary['creator'], 'adelin')
        self.assertEqual(summary['status'], 'new')
        self.assertEqual(summary['turns'], 0)

    def test_repo_endpoint_reports_the_push_branch(self):
        with patch.object(runs, 'current_branch', return_value='feature/demo'),                 patch.object(runs, 'remote_ref', return_value='origin/feature/demo'):
            self.assertEqual(self.client.get('/repo').json(), {'branch': 'feature/demo', 'remote': 'origin/feature/demo'})
        with patch.object(runs, 'current_branch', return_value=None):
            self.assertEqual(self.client.get('/repo').json(), {'branch': None, 'remote': None})

    def test_chat_and_run_lists_include_push_state(self):
        chat = self.start_run()
        fake = {'branch': 'main', 'remote': 'origin/main', 'states': {chat['run_name']: 'changed'}}
        with patch.object(runs, 'push_states', return_value=fake):
            listed = {item['id']: item for item in self.client.get('/chats').json()['chats']}
            self.assertEqual(listed[chat['id']]['run']['push_state'], 'changed')
            [run] = [r for r in self.client.get('/runs').json()['runs'] if r['run_id'] == chat['run_name']]
            self.assertEqual(run['push_state'], 'changed')

    def test_push_note_is_validated_by_the_api(self):
        chat = self.start_run()
        response = self.client.post(f"/runs/{chat['run_name']}/push",
                                    json={'creator': 'adelin', 'note': 'x' * (runs.MAX_NOTE_CHARS + 1)})
        self.assertEqual(response.status_code, 422)

    def test_run_folder_records_everything(self):
        chat = self.start_run()
        name = chat['run_name']
        folder = runs.RUNS_ROOT / name
        self.assertRegex(name, r'^adelin_\d{8}-\d{4}_distributed-system$')
        self.assertEqual(chat['title'], 'distributed system')
        for sub in ('workspace', 'build', 'test', 'results'):
            self.assertTrue((folder / sub).is_dir(), sub)
        info = json.loads((folder / 'run.json').read_text())
        self.assertEqual(info['creator'], 'adelin')
        self.assertEqual(info['status'], 'new')
        self.assertIsNone(info['continued_from'])
        self.assertTrue(datetime.fromisoformat(info['created_at']).tzinfo)   # timezone kept

        operations = [('WriteFile', {'path': 'demo/src/main.c', 'content': 'int main(void) { for (;;) {} }'}),
                      ('compile_firmware', {'project_dir': 'demo'}), ('run_qemu', {})]

        def fake_build(project):
            for file_name, data in [('kernel.elf', b'elf'), ('kernel.bin', b'bin'), ('build.log', b'gcc ok')]:
                (project / file_name).write_bytes(data)
            return runs_stage_result(project)

        qemu = AsyncMock(return_value={'execution_status': 'observation_complete',
                                       'uart_output': 'HIL:BOOT\nUART ready\n', 'qemu_errors': '',
                                       'stopped_by': 'observation_limit'})
        with patch.object(main.firmware_build, 'run', side_effect=fake_build), \
                patch.object(main.firmware_qemu, 'observe', new=qemu):
            response = self.send(chat['id'], 'Build and run the demo', fake_file_model(operations))
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(Path(response.json()['workspace']), folder / 'workspace')

        self.assertTrue((folder / 'workspace/demo/src/main.c').is_file())
        self.assertEqual((folder / 'build/demo/kernel.bin').read_bytes(), b'bin')
        self.assertEqual((folder / 'build/demo/build.log').read_text(), 'gcc ok')
        logs = list((folder / 'test').glob('qemu_*.log'))
        self.assertEqual(len(logs), 1)
        self.assertIn('UART ready', logs[0].read_text())
        turns = [json.loads(line) for line in (folder / 'conversation.jsonl').read_text().splitlines()]
        self.assertEqual(len(turns), 1)
        self.assertEqual(turns[0]['task'], 'Build and run the demo')
        self.assertEqual(turns[0]['outcome'], 'completed')
        self.assertTrue(turns[0]['logs'])
        self.assertTrue(json.loads((folder / 'session.json').read_text()))     # the agent's memory
        info = json.loads((folder / 'run.json').read_text())
        self.assertEqual((info['status'], info['turns']), ('completed', 1))
        self.assertNotIn('offline-runs-key', ''.join(p.read_text(errors='ignore') for p in folder.rglob('*') if p.is_file()))

    def test_failed_turn_is_recorded_without_a_fake_answer(self):
        chat = self.start_run()

        async def broken(model, llm_request, stream=False):
            raise ConnectionError('provider down')
            yield

        self.assertEqual(self.send(chat['id'], 'Do something', broken).status_code, 502)
        folder = runs.RUNS_ROOT / chat['run_name']
        turn = json.loads((folder / 'conversation.jsonl').read_text().splitlines()[0])
        self.assertEqual(turn['outcome'], 'failed')
        self.assertIsNone(turn['result'])
        self.assertEqual(json.loads((folder / 'run.json').read_text())['status'], 'failed')

    def test_list_runs_shows_local_and_pulled_runs(self):
        mine = self.start_run('Adelin', 'mine')
        pulled = runs.create_run('ben', 'from github', chat_id='not-on-this-computer', model='m')
        listed = {run['run_id']: run for run in self.client.get('/runs').json()['runs']}
        self.assertEqual(listed[mine['run_name']]['local_chat_id'], mine['id'])
        self.assertEqual(listed[mine['run_name']]['origin'], 'local')
        self.assertIsNotNone(listed[pulled['run_id']]['local_chat_id'])   # synced in as a chat
        self.assertEqual(listed[pulled['run_id']]['origin'], 'pulled')
        detail = self.client.get(f"/runs/{mine['run_name']}").json()
        self.assertEqual((detail['creator'], detail['turns']), ('adelin', []))
        self.assertEqual(self.client.get('/runs/not_a_run').status_code, 422)

    def test_another_computer_continues_with_files_history_and_memory(self):
        # Computer A: Adelin runs a turn, then their run folder is "pushed".
        original = self.start_run('Adelin', 'distributed system')
        first = self.send(original['id'], 'Remember the code word KESTREL', fake_file_model([
            ('WriteFile', {'path': 'node/src/main.c', 'content': 'int main(void) { return 0; }'}),
        ]))
        self.assertEqual(first.status_code, 200, first.text)
        source = runs.RUNS_ROOT / original['run_name']
        before = folder_hash(source)

        # Computer B: empty local database, same runs/ folder after "git pull".
        self.use_computer('computer-b')
        [pulled] = self.client.get('/chats').json()['chats']          # appears after git pull
        self.assertEqual((pulled['run_name'], pulled['origin']), (original['run_name'], 'pulled'))
        history = self.client.get(f"/chats/{pulled['id']}").json()
        self.assertEqual([run['task'] for run in history['runs']], ['Remember the code word KESTREL'])
        refused = self.client.post('/tasks', json={'task': 'Change it', 'chat_id': pulled['id']})
        self.assertEqual(refused.status_code, 409)                       # read-only: continue instead
        self.assertIn('Continue', refused.json()['detail'])
        self.assertEqual(self.client.delete(f"/chats/{pulled['id']}").status_code, 409)
        response = self.client.post(f"/runs/{original['run_name']}/continue", json={'creator': 'Ben'})
        self.assertEqual(response.status_code, 201, response.text)
        copy = response.json()
        self.assertRegex(copy['run_name'], r'^ben_\d{8}-\d{4}_distributed-system-cont$')
        self.assertEqual(copy['run']['continued_from'], original['run_name'])
        self.assertEqual([run['task'] for run in copy['runs']], ['Remember the code word KESTREL'])  # history shown

        async def follow_up(model, llm_request, stream=False):
            history = '\n'.join(part.text for content in llm_request.contents
                                for part in content.parts or [] if part.text)
            self.assertIn('Remember the code word KESTREL', history)   # the agent remembers A's chat
            files = (runs.RUNS_ROOT / copy['run_name'] / 'workspace/node/src/main.c')
            self.assertTrue(files.is_file())                            # and has A's files
            async for event in reply('The code word was KESTREL.')(model, llm_request, stream):
                yield event

        second = self.send(copy['id'], 'What was the code word?', follow_up)
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(second.json()['final_response'], 'The code word was KESTREL.')
        self.assertEqual(folder_hash(source), before)                   # A's run folder is untouched
        new_turns = runs.read_turns(copy['run_name'])
        self.assertEqual([turn['task'] for turn in new_turns],
                         ['Remember the code word KESTREL', 'What was the code word?'])
        self.assertEqual(new_turns[0]['imported_from'], original['run_name'])

    def test_continue_on_same_computer_keeps_both_conversations(self):
        original = self.start_run('Adelin', 'uart demo')
        self.send(original['id'], 'Hello', reply('Hi'))
        copy = self.client.post(f"/runs/{original['run_name']}/continue",
                                json={'creator': 'Adelin', 'description': 'uart demo try two'}).json()
        self.assertRegex(copy['run_name'], r'^adelin_\d{8}-\d{4}_uart-demo-try-two$')
        self.assertEqual(len(self.client.get(f"/chats/{original['id']}").json()['runs']), 1)
        self.assertEqual(len(self.client.get(f"/chats/{copy['id']}").json()['runs']), 1)


class SyncTests(RunsTestCase):
    """runs/ is the source of truth; the chat list follows it."""

    def chat_ids(self):
        return [chat['id'] for chat in self.client.get('/chats').json()['chats']]

    def test_deleted_run_folder_removes_its_chat(self):
        chat = self.start_run('Adelin', 'to be removed')
        self.send(chat['id'], 'Hello', reply('Hi'))
        shutil.rmtree(runs.RUNS_ROOT / chat['run_name'])            # e.g. removed by git pull
        self.assertNotIn(chat['id'], self.chat_ids())
        self.assertEqual(self.client.get(f"/chats/{chat['id']}").status_code, 404)
        self.assertNotIn(chat['run_name'], [run['run_id'] for run in self.client.get('/runs').json()['runs']])

    def test_deleting_a_run_deletes_its_folder(self):
        chat = self.start_run('Adelin', 'delete me')
        response = self.client.delete(f"/chats/{chat['id']}")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertFalse((runs.RUNS_ROOT / chat['run_name']).exists())
        self.assertNotIn(chat['id'], self.chat_ids())               # and it does not come back

    def test_new_turns_from_another_computer_are_imported(self):
        chat = self.start_run('Adelin', 'two computers')
        self.send(chat['id'], 'First message', reply('First answer'))
        folder = runs.RUNS_ROOT / chat['run_name']
        # Simulate the same run updated elsewhere and pulled: one more turn and memory.
        turn = {'turn_id': 'from-other-computer', 'task': 'Second message', 'created_at': '2099-01-01T00:00:00+00:00',
                'outcome': 'completed', 'result': {'final_response': 'Second answer', 'model': 'm',
                                                   'session_id': chat['id'], 'workspace': ''}, 'logs': []}
        runs.append_turn(chat['run_name'], turn)
        events = json.loads((folder / 'session.json').read_text())
        from google.adk.events import Event
        for author, role, text in [('user', 'user', 'Second message'), ('firmware_agent', 'model', 'Second answer')]:
            events.append(json.loads(Event(author=author, invocation_id='other', content=types.Content(
                role=role, parts=[types.Part(text=text)])).model_dump_json(exclude_none=True)))
        runs.save_session(chat['run_name'], events)
        runs.update_run(chat['run_name'], turns=2)

        self.assertIn(chat['id'], self.chat_ids())
        tasks = [run['task'] for run in self.client.get(f"/chats/{chat['id']}").json()['runs']]
        self.assertEqual(tasks, ['First message', 'Second message'])

        async def follow_up(model, llm_request, stream=False):
            history = '\n'.join(part.text for content in llm_request.contents for part in content.parts or [] if part.text)
            self.assertIn('Second answer', history)                  # the agent's memory was updated
            async for event in reply('ok')(model, llm_request, stream):
                yield event

        self.assertEqual(self.send(chat['id'], 'Third message', follow_up).status_code, 200)

    def test_older_conversation_can_be_saved_as_a_run(self):
        # A conversation from before run folders: no run_name, files in the shared workspace.
        store = main.get_store()
        chat = store.create_chat(title='old conversation', created_at='2026-11-18T03:36:36+00:00')
        store.start_run(chat['id'], 'old-turn', 'Write a scheduler')
        store.finish_run('old-turn', 'completed', {'final_response': 'Done', 'model': 'm',
                                                    'session_id': chat['id'], 'workspace': ''})
        legacy = main.WORKSPACE_ROOT / 'uart-demo'
        (legacy / 'src').mkdir(parents=True)
        (legacy / 'src' / 'main.c').write_text('int main(void) { for (;;) {} }')
        for name in ('kernel.elf', 'kernel.bin', 'build.log'):
            (legacy / name).write_text(name)
        (legacy / 'test_firmware').mkdir()
        (legacy / 'test_firmware' / 'qemu.log').write_text('')         # leftover, not copied
        self.assertIsNone(store.get_chat(chat['id'])['run_name'])

        response = self.client.post(f"/chats/{chat['id']}/adopt", json={'creator': 'Adelin', 'description': 'fifo scheduler os'})
        self.assertEqual(response.status_code, 200, response.text)
        saved = response.json()
        created = datetime.fromisoformat('2026-11-18T03:36:36+00:00').astimezone()
        self.assertEqual(saved['run_name'], f"adelin_{created:%Y%m%d-%H%M}_fifo-scheduler-os")   # original start time
        folder = runs.RUNS_ROOT / saved['run_name']
        self.assertTrue((folder / 'workspace/uart-demo/src/main.c').is_file())
        self.assertFalse((folder / 'workspace/uart-demo/test_firmware').exists())
        self.assertEqual((folder / 'build/uart-demo/kernel.bin').read_text(), 'kernel.bin')
        self.assertEqual([turn['task'] for turn in runs.read_turns(saved['run_name'])], ['Write a scheduler'])
        info = runs.read_run(saved['run_name'])
        self.assertEqual((info['creator'], info['status'], info['turns'], info['chat_id']),
                         ('adelin', 'completed', 1, chat['id']))
        # It is now a normal run: listed, kept by sync, and cannot be saved twice.
        self.assertIn(chat['id'], self.chat_ids())
        self.assertEqual(self.client.get(f"/chats/{chat['id']}").json()['run_name'], saved['run_name'])
        again = self.client.post(f"/chats/{chat['id']}/adopt", json={'creator': 'Adelin', 'description': 'x'})
        self.assertEqual(again.status_code, 409)
        self.assertEqual(self.client.post('/chats/00000000-0000-0000-0000-000000000000/adopt',
                                          json={'creator': 'Adelin', 'description': 'x'}).status_code, 404)

    def test_sync_is_idempotent(self):
        runs.create_run('ben', 'pulled once', chat_id='x', model='m')
        first, second = self.chat_ids(), self.chat_ids()
        self.assertEqual(first, second)
        self.assertEqual(len(first), 1)


def runs_stage_result(project):
    from .compiler import StageResult
    return StageResult('build', True, 'test build', artifacts={
        'elf': str(project / 'kernel.elf'), 'bin': str(project / 'kernel.bin'), 'length': 3})


def git(repo, *args):
    result = subprocess.run(['git', '-c', 'user.name=Test', '-c', 'user.email=test@example.com', *args],
                            cwd=repo, capture_output=True, text=True)
    if result.returncode != 0:
        raise AssertionError(f'git {" ".join(args)} failed: {result.stdout}{result.stderr}')
    return result.stdout


@unittest.skipUnless(shutil.which('git'), 'git not installed')
class GitSharingTests(unittest.TestCase):
    """Real git against a local bare repository standing in for GitHub."""

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.remote = self.root / 'github.git'
        git(self.root, 'init', '--bare', '-b', 'main', str(self.remote))
        seed = self.root / 'seed'
        git(self.root, 'clone', str(self.remote), str(seed))
        shutil.copyfile(Path(__file__).resolve().parents[2] / '.gitignore', seed / '.gitignore')
        (seed / 'README.md').write_text('repo\n')
        git(seed, 'add', '.')
        git(seed, 'commit', '-m', 'start')
        git(seed, 'push', 'origin', 'main')
        identity = patch.dict('os.environ', {'GIT_AUTHOR_NAME': 'Test', 'GIT_AUTHOR_EMAIL': 'test@example.com',
                                             'GIT_COMMITTER_NAME': 'Test', 'GIT_COMMITTER_EMAIL': 'test@example.com'})
        identity.start()
        self.addCleanup(identity.stop)

    def laptop(self, name):
        repo = self.root / name
        git(self.root, 'clone', str(self.remote), str(repo))
        return repo

    def make_run(self, repo, creator, description, minute):
        when = datetime(2026, 11, 30, 14, minute, tzinfo=PACIFIC)
        info = runs.create_run(creator, description, chat_id='c', model='m', root=repo / 'runs', when=when)
        folder = repo / 'runs' / info['run_id']
        (folder / 'workspace' / 'main.c').write_text(f'// {creator}\n')
        (folder / 'build').mkdir(exist_ok=True)
        (folder / 'build' / 'kernel.bin').write_bytes(b'\x00\x01')
        (folder / 'test' / 'qemu_1.log').write_text('HIL:BOOT\n')
        runs.update_run(info['run_id'], root=repo / 'runs', status='completed', turns=1)
        return info['run_id']

    def test_push_commits_only_the_run_folder_with_builds_and_logs(self):
        laptop = self.laptop('adelin-laptop')
        (laptop / 'unrelated.txt').write_text('work in progress')
        git(laptop, 'add', 'unrelated.txt')                       # staged, but must not be pushed
        name = self.make_run(laptop, 'adelin', 'distributed system', 5)
        result = runs.push_run(name, 'Adelin', root=laptop / 'runs', repo=laptop)
        self.assertTrue(result['committed'])
        files = git(self.remote, 'ls-tree', '-r', '--name-only', 'main').split()
        self.assertIn(f'runs/{name}/build/kernel.bin', files)    # builds are pushed despite *.bin ignore
        self.assertIn(f'runs/{name}/test/qemu_1.log', files)     # logs are pushed despite *.log ignore
        self.assertNotIn('unrelated.txt', files)
        self.assertEqual(git(self.remote, 'log', '-1', '--format=%s', 'main').strip(), f'run: {name}')

    def test_two_laptops_push_and_pull_each_others_runs(self):
        adelin, ben = self.laptop('adelin-laptop'), self.laptop('ben-laptop')
        first = self.make_run(adelin, 'adelin', 'distributed system', 5)
        second = self.make_run(ben, 'ben', 'uart hello', 6)
        runs.push_run(first, 'adelin', root=adelin / 'runs', repo=adelin)
        runs.push_run(second, 'ben', root=ben / 'runs', repo=ben)      # remote moved: rebase, no conflict
        git(adelin, 'pull')
        listed = [run['run_id'] for run in runs.list_runs(adelin / 'runs')]
        self.assertEqual(sorted(listed), sorted([first, second]))

    def test_branch_merges_into_main_without_conflicts(self):
        laptop = self.laptop('adelin-laptop')
        git(laptop, 'switch', '-c', 'feature/experiment')
        on_branch = self.make_run(laptop, 'adelin', 'branch run', 5)
        runs.push_run(on_branch, 'adelin', root=laptop / 'runs', repo=laptop)

        other = self.laptop('ben-laptop')                             # meanwhile, on main
        on_main = self.make_run(other, 'ben', 'main run', 6)
        runs.push_run(on_main, 'ben', root=other / 'runs', repo=other)

        git(laptop, 'switch', 'main')
        git(laptop, 'pull')
        merge = subprocess.run(['git', 'merge', '--no-edit', 'feature/experiment'], cwd=laptop,
                               capture_output=True, text=True)
        self.assertEqual(merge.returncode, 0, merge.stdout + merge.stderr)
        self.assertNotIn('CONFLICT', merge.stdout)
        self.assertEqual(sorted(run['run_id'] for run in runs.list_runs(laptop / 'runs')),
                         sorted([on_branch, on_main]))

    def test_push_adds_an_optional_note_to_the_fixed_commit_message(self):
        laptop = self.laptop('adelin-laptop')
        name = self.make_run(laptop, 'adelin', 'uart hello', 5)
        result = runs.push_run(name, 'adelin', root=laptop / 'runs', repo=laptop, note='  UART verified in QEMU ')
        self.assertEqual(result['message'], f'run: {name} — UART verified in QEMU')
        self.assertEqual(git(self.remote, 'log', '-1', '--format=%s', 'main').strip(),
                         f'run: {name} — UART verified in QEMU')

    def test_push_refuses_bad_notes_before_touching_git(self):
        laptop = self.laptop('adelin-laptop')
        name = self.make_run(laptop, 'adelin', 'uart hello', 5)
        with self.assertRaisesRegex(runs.RunError, 'one line'):
            runs.push_run(name, 'adelin', root=laptop / 'runs', repo=laptop, note='first\nsecond')
        with self.assertRaisesRegex(runs.RunError, 'under'):
            runs.push_run(name, 'adelin', root=laptop / 'runs', repo=laptop, note='x' * (runs.MAX_NOTE_CHARS + 1))
        self.assertEqual(git(laptop, 'status', '--porcelain', '--', 'runs').strip()[:2], '??')  # nothing staged

    def states(self, laptop):
        runs.forget_push_states()
        return runs.push_states(root=laptop / 'runs', repo=laptop)

    def test_push_state_follows_the_run_through_push_and_new_work(self):
        laptop = self.laptop('adelin-laptop')
        name = self.make_run(laptop, 'adelin', 'uart hello', 5)
        result = self.states(laptop)
        self.assertEqual((result['branch'], result['remote']), ('main', 'origin/main'))
        self.assertEqual(result['states'], {name: 'not_pushed'})
        runs.push_run(name, 'adelin', root=laptop / 'runs', repo=laptop)
        self.assertEqual(self.states(laptop)['states'], {name: 'pushed'})     # cache cleared by the push too
        (laptop / 'runs' / name / 'workspace' / 'main.c').write_text('// edited' + chr(10))
        self.assertEqual(self.states(laptop)['states'], {name: 'changed'})    # tracked file modified
        git(laptop, 'checkout', '--', f'runs/{name}/workspace/main.c')
        (laptop / 'runs' / name / 'results' / 'plot.txt').write_text('new result')
        self.assertEqual(self.states(laptop)['states'], {name: 'changed'})    # new untracked file
        (laptop / 'runs' / name / 'results' / 'plot.txt').unlink()
        self.assertEqual(self.states(laptop)['states'], {name: 'pushed'})

    def test_push_state_of_pulled_runs_and_branches_without_a_remote(self):
        adelin, ben = self.laptop('adelin-laptop'), self.laptop('ben-laptop')
        name = self.make_run(adelin, 'adelin', 'uart hello', 5)
        runs.push_run(name, 'adelin', root=adelin / 'runs', repo=adelin)
        git(ben, 'pull')
        self.assertEqual(self.states(ben)['states'], {name: 'pushed'})        # pulled runs are on GitHub
        git(ben, 'switch', '-c', 'feature/local-only')
        result = self.states(ben)
        self.assertIsNone(result['remote'])
        self.assertEqual(result['states'], {name: 'not_pushed'})              # not on this branch on GitHub

    def test_push_state_outside_a_git_repository_is_not_pushed(self):
        folder = self.root / 'no-repo'
        runs.create_run('adelin', 'demo', chat_id='c', model='m', root=folder / 'runs')
        runs.forget_push_states()
        self.assertEqual(runs.push_states(root=folder / 'runs', repo=folder)['states'],
                         {name: 'not_pushed' for name in [r['run_id'] for r in runs.list_runs(folder / 'runs')]})

    def test_current_branch(self):
        laptop = self.laptop('adelin-laptop')
        self.assertEqual(runs.current_branch(laptop), 'main')
        git(laptop, 'switch', '-c', 'feature/experiment')
        self.assertEqual(runs.current_branch(laptop), 'feature/experiment')
        git(laptop, 'switch', '--detach')
        self.assertIsNone(runs.current_branch(laptop))
        self.assertIsNone(runs.current_branch(self.root / 'not-a-repo'))

    def test_push_refuses_unsafe_runs(self):
        laptop = self.laptop('adelin-laptop')
        name = self.make_run(laptop, 'adelin', 'demo', 5)
        with self.assertRaisesRegex(runs.RunError, 'Only adelin'):
            runs.push_run(name, 'ben', root=laptop / 'runs', repo=laptop)   # someone else's run
        folder = laptop / 'runs' / name
        (folder / 'results' / 'notes.txt').write_text('key AIzaSyA1234567890abcdefghijklmnopqrstu')
        with self.assertRaisesRegex(runs.RunError, 'API key'):
            runs.push_run(name, 'adelin', root=laptop / 'runs', repo=laptop)
        (folder / 'results' / 'notes.txt').unlink()
        (folder / 'results' / 'big.bin').write_bytes(b'\0' * (runs.MAX_FILE_BYTES + 1))
        with self.assertRaisesRegex(runs.RunError, 'not pushed'):
            runs.push_run(name, 'adelin', root=laptop / 'runs', repo=laptop)
        self.assertNotIn('runs/', git(self.remote, 'ls-tree', '-r', '--name-only', 'main'))


if __name__ == '__main__':
    unittest.main()
