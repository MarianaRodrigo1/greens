import io
import json
from pathlib import Path
import sys
import tarfile
import tempfile
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from deploy import Deployment, FTPS, LOCK, MAINTENANCE, STATE, encoded
from site_package import build, load, sha256


class MemoryStore:
    def __init__(self):
        self.data, self.dirs = {}, set()
        self.fail_rename = None

    def connect(self):
        pass

    def ensure(self, path):
        bits = path.split("/")
        self.dirs.update("/".join(bits[:i]) for i in range(1, len(bits)))

    def mkdir(self, path):
        if path in self.dirs:
            raise RuntimeError("exists")
        self.dirs.add(path)

    def read(self, path):
        return self.data.get(path)

    def put(self, path, data):
        self.ensure(path)
        self.data[path] = data

    def rename(self, source, target):
        if target == self.fail_rename:
            self.fail_rename = None
            raise ConnectionError("injected publication failure")
        self.put(target, self.data.pop(source))

    def delete(self, path):
        self.data.pop(path, None)

    def rmdir(self, path):
        self.dirs.discard(path)

    def files(self):
        return [p for p in self.data if not p.startswith((".deploy/", ".well-known/", "cgi-bin/"))]


class Releases(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as directory:
            cls.archives = {}
            for commit in ("a" * 40, "b" * 40):
                path = Path(directory) / (commit + ".tar.gz")
                build(commit, output=path)
                if commit == "b" * 40:
                    # The failed promotion must restore changed page bytes, too.
                    with tarfile.open(path, "r:gz") as archive:
                        members = {item.name: archive.extractfile(item).read() for item in archive}
                    members["site/404.html"] += b"\n<!-- second release fixture -->\n"
                    manifest = json.loads(members["manifest.json"])
                    manifest["files"]["404.html"] = sha256(members["site/404.html"])
                    members["manifest.json"] = encoded(manifest)
                    with tarfile.open(path, "w:gz") as archive:
                        for name, body in members.items():
                            info = tarfile.TarInfo(name)
                            info.size = len(body)
                            archive.addfile(info, io.BytesIO(body))
                cls.archives[commit] = path.read_bytes()

    def setUp(self):
        self.store = MemoryStore()
        self.check_calls = []
        self.deployment = Deployment(self.store, self.check)
        self.a, self.b = "a" * 40, "b" * 40

    def check(self, manifest, files):
        self.assertNotIn(MAINTENANCE, self.store.data)
        for path, body in files.items():
            self.assertEqual(self.store.read(path), body)
        self.check_calls.append(manifest["sha"])

    def bootstrap(self):
        self.deployment.prepare(self.archives[self.a], True)
        self.deployment.publish(self.archives[self.a], bootstrap=True)

    def test_explicit_bootstrap_and_idempotent_deploy(self):
        with self.assertRaises(RuntimeError):
            self.deployment.publish(self.archives[self.a])
        self.bootstrap()
        before = dict(self.store.data)
        self.deployment.publish(self.archives[self.a])
        self.assertEqual(before, self.store.data)
        self.assertEqual(json.loads(self.store.read(STATE))["current"], self.a)

    def test_rerun_with_new_build_metadata_keeps_the_live_artifact(self):
        self.bootstrap()
        before = dict(self.store.data)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'rerun.tar.gz'
            build(self.a, run_url='a-new-workflow-run', output=path)
            self.deployment.publish(path.read_bytes())
        self.assertEqual(before, self.store.data)

    def test_wordpress_must_be_archived_before_bootstrap(self):
        self.store.put("wp-config.php", b"database secrets")
        self.deployment.prepare(self.archives[self.a], True)
        with self.assertRaisesRegex(RuntimeError, "unmanaged"):
            self.deployment.publish(self.archives[self.a], bootstrap=True)
        self.assertIn(MAINTENANCE, self.store.data)

    def test_failed_maintenance_preparation_restores_wordpress_rules(self):
        original = b"Original WordPress rewrite rules"
        self.store.put(".htaccess", original)
        def verify():
            raise RuntimeError("maintenance was not honored")
        with self.assertRaises(RuntimeError):
            self.deployment.prepare(self.archives[self.a], True, verify)
        self.assertEqual(self.store.read(".htaccess"), original)
        self.assertNotIn(MAINTENANCE, self.store.data)
        self.assertIsNone(self.store.read(".deploy/bootstrap.json"))

    def test_failed_publication_restores_previous_release(self):
        self.bootstrap()
        self.store.fail_rename = "index.html"
        with self.assertRaises(ConnectionError):
            self.deployment.publish(self.archives[self.b])
        self.assertEqual(json.loads(self.store.read(STATE))["current"], self.a)
        self.assertNotIn(MAINTENANCE, self.store.data)
        self.check(*load(self.archives[self.a]))

    def test_failed_public_smoke_check_restores_previous_release(self):
        self.bootstrap()
        def check(manifest, files):
            if manifest["sha"] == self.b:
                raise RuntimeError("injected public health failure")
            self.check(manifest, files)
        self.deployment.check = check
        with self.assertRaisesRegex(RuntimeError, "health failure"):
            self.deployment.publish(self.archives[self.b])
        self.assertEqual(json.loads(self.store.read(STATE))["current"], self.a)
        self.assertNotIn(MAINTENANCE, self.store.data)

    def test_failed_recovery_keeps_maintenance(self):
        self.bootstrap()
        self.store.fail_rename = "index.html"
        original_put = self.store.put
        def put(path, data):
            if path == "index.html":
                raise ConnectionError("injected recovery failure")
            original_put(path, data)
        self.store.put = put
        with self.assertRaises(ConnectionError):
            self.deployment.publish(self.archives[self.b])
        self.assertIn(MAINTENANCE, self.store.data)

    def test_lock_blocks_competing_publisher(self):
        self.store.dirs.add(LOCK)
        with self.assertRaisesRegex(RuntimeError, "lock"):
            self.deployment.publish(self.archives[self.a])
        self.assertIn(LOCK, self.store.dirs)

    def test_drift_blocks_publication_and_manual_rollback_repairs_it(self):
        self.bootstrap()
        self.store.put("index.html", b"unexpected edit")
        with self.assertRaisesRegex(RuntimeError, "drift"):
            self.deployment.publish(self.archives[self.b])
        self.deployment.publish(rollback=self.a)
        self.check(*load(self.archives[self.a]))

    def test_rollback_selects_only_successful_retained_releases(self):
        self.bootstrap()
        with self.assertRaisesRegex(RuntimeError, "retained"):
            self.deployment.publish(rollback=self.b)
        self.deployment.publish(self.archives[self.b])
        self.deployment.publish(rollback=self.a)
        self.assertEqual(json.loads(self.store.read(STATE))["current"], self.a)

    def test_archive_rejects_traversal(self):
        output = io.BytesIO()
        with tarfile.open(fileobj=output, mode="w:gz") as tar:
            info = tarfile.TarInfo("../outside")
            info.size = 1
            tar.addfile(info, io.BytesIO(b"x"))
        with self.assertRaises(ValueError):
            load(output.getvalue())

    def test_pureftpd_quota_is_server_managed(self):
        store = object.__new__(FTPS)
        store.ftp = SimpleNamespace(mlsd=lambda path: [
            (".ftpquota", {"type": "file"}),
            (".nocache", {"type": "file"}),
            (".well-known", {"type": "dir"}),
            ("index.php", {"type": "file"}),
        ])
        self.assertEqual(store.files(), ["index.php"])

    def test_interrupted_upload_reconnects_before_retrying(self):
        store = object.__new__(FTPS)
        files = {}
        calls = []
        class FakeFTP:
            sock = SimpleNamespace(settimeout=lambda timeout: None)
            def storbinary(self, command, stream, blocksize):
                calls.append(command)
                if len(calls) == 1:
                    raise BrokenPipeError("controlled interrupted transfer")
                files[command[5:]] = stream.read()
            def rename(self, source, target): files[target] = files.pop(source)
            def getresp(self): return '226 recovered'
        store.ftp = FakeFTP()
        store.ensure = lambda path: None
        store.connect = lambda: calls.append('reconnect')
        store.delete = lambda path: files.pop(path, None)
        store.put('index.html', b'complete file')
        self.assertIn('reconnect', calls)
        self.assertEqual(files['index.html'], b'complete file')

    def test_interrupted_download_discards_partial_data(self):
        store = object.__new__(FTPS)
        calls = []
        class FakeFTP:
            def retrbinary(self, command, receive):
                calls.append(command)
                if len(calls) == 1:
                    receive(b'partial')
                    raise ConnectionError('controlled interrupted download')
                receive(b'complete')
        store.ftp = FakeFTP()
        store.connect = lambda: None
        self.assertEqual(store.read('index.html'), b'complete')

    def test_lock_cleanup_reconnects_after_a_lost_connection(self):
        original_delete = self.store.delete
        failed = []
        def delete(path):
            if path == LOCK + '/owner.json' and not failed:
                failed.append(True)
                raise ConnectionError('controlled cleanup connection failure')
            original_delete(path)
        self.store.delete = delete
        with self.assertRaises(RuntimeError):
            self.deployment.publish(self.archives[self.a])
        self.assertNotIn(LOCK, self.store.dirs)


if __name__ == "__main__":
    unittest.main()
