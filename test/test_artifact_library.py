import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend import artifact_library as library


class ArtifactLibraryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.enter_patch("ROOT", self.root / "temporary_artifacts")
        self.enter_patch("archives", lambda access: ([], 0))
        self.enter_patch("targets", lambda access: [])
        self.owner = library.Access("team1", "abc", "author", False)
        self.reader = library.Access("team1", "def", "reader", False)
        self.admin = library.Access("team1", "ghi", "manager", True)
        self.other = library.Access("team2", "abc", "author", True)
        self.user = self.owner
        app = FastAPI()
        app.include_router(library.router)
        app.dependency_overrides[library.authorize] = lambda: self.user
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def enter_patch(self, name, value):
        ctx = patch.object(library, name, value)
        ctx.start()
        self.addCleanup(ctx.stop)

    def upload(self, name="构建包.zip", payload=b"abc", **params):
        return self.client.put("/artifacts/temporary", params={"name": name, **params},
                               content=payload)

    def items(self):
        return self.client.get("/artifacts").json()["items"]

    def test_private_default_shared_read_and_delete_permissions(self):
        private = self.upload().json()
        shared = self.upload(shared=True, days=3).json()
        self.assertNotEqual(private["id"], shared["id"])
        self.assertEqual(private["expires"] - private["created"], library.DAY)
        self.assertEqual(shared["expires"] - shared["created"], 3 * library.DAY)
        url = "/artifacts/temporary/" + shared["id"]
        for self.user in [self.reader, self.admin, self.other]:
            self.assertEqual([x["id"] for x in self.items()],
                             [] if self.user == self.other else [shared["id"]])
            for key in [private["id"]] + ([shared["id"]] if self.user == self.other else []):
                target = "/artifacts/temporary/" + key
                self.assertEqual(self.client.get(target + "/download").status_code, 404)
                self.assertEqual(self.client.get(target + "/verify").status_code, 404)
                self.assertEqual(self.client.delete(target).status_code, 404)
        self.user = self.reader
        self.assertEqual(self.client.get(url + "/download").content, b"abc")
        self.assertEqual(self.client.delete(url).status_code, 403)
        self.user = self.admin
        self.assertEqual(self.client.delete(url).status_code, 200)
        self.user = self.owner
        self.assertEqual(self.client.delete("/artifacts/temporary/" + private["id"]).status_code, 200)

    def test_workflow_and_team_grants_are_independent(self):
        key = self.upload().json()["id"]
        path = "/artifacts/temporary/" + key + "/access"
        cfg = dict(team_id=self.owner.team, pipeline_id="consumer", git_url="https://example.org/r.git",
                   branch="main", workflow_path=".github/workflows/use.yml",
                   project_type="github_actions", git_ref_type="branch")
        binding = {"id": "consumer", "source": [cfg["git_url"], cfg["branch"], cfg["workflow_path"]]}
        self.enter_patch("target_binding", lambda *args: binding)
        self.assertTrue(self.client.put(path, params={"shared": True}).json()["shared"])
        with self.assertRaises(ValueError):
            library.transfer(cfg, key)
        self.user = self.reader
        self.assertEqual(self.client.put(path, params={"target": "consumer"}).status_code, 403)
        self.user = self.owner
        self.assertTrue(self.client.put(path, params={"target": "consumer"}).json()["shared"])
        self.assertEqual(self.client.put(path, params={"shared": False}).json()["target"], "consumer")
        self.assertEqual(library.transfer(cfg, key)[1].read_bytes(), b"abc")
        for attr in ("team_id", "pipeline_id", "branch", "git_ref_type", "git_url", "workflow_path"):
            with self.subTest(attr=attr), self.assertRaises(ValueError):
                library.transfer({**cfg, attr: "other"}, key)
        self.client.put(path, params={"target": ""})
        with self.assertRaises(ValueError):
            library.transfer(cfg, key)

    def test_reference_has_no_copy_and_preserves_original(self):
        original = self.root / "original.jar"
        original.write_bytes(b"xyz")
        info = {"size": 3, "sha256": hashlib.sha256(b"xyz").hexdigest()}
        self.enter_patch("archived_file", lambda *args, **kwargs: (original, info))
        ref = {"pipeline": "upstream", "artifact": "a" * 64, "file": original.name}
        row = self.client.post("/artifacts/temporary/from-archive", json=ref).json()
        self.assertTrue(row["reference"])
        self.assertFalse((self.owner.folder / row["id"] / "blob").exists())
        url = "/artifacts/temporary/" + row["id"]
        self.assertEqual(self.client.get(url + "/download").content, b"xyz")
        self.assertEqual(self.client.delete(url).status_code, 200)
        self.assertEqual(original.read_bytes(), b"xyz")

    def test_hash_expiry_and_cleanup_isolated(self):
        archive = self.root / "file_ci"
        archive.mkdir()
        (archive / "blob").write_bytes(b"keep")
        row = self.upload(days=1).json()
        url = "/artifacts/temporary/" + row["id"]
        actual = self.client.get(url + "/verify").json()
        self.assertEqual(actual["sha256"], hashlib.sha256(b"abc").hexdigest())
        path = self.owner.folder / row["id"]
        (path / "blob").write_bytes(b"abd")
        self.assertEqual(self.client.get(url + "/download").status_code, 409)
        self.assertEqual(self.client.get(url + "/verify").status_code, 409)
        with patch.object(library.time, "time", return_value=row["expires"]):
            self.assertEqual(self.items(), [])
            self.assertEqual(self.client.get(url + "/download").status_code, 404)
            library.cleanup()
        self.assertFalse(path.exists())
        self.assertEqual((archive / "blob").read_bytes(), b"keep")

    def test_invalid_incomplete_and_oversized_uploads_never_appear(self):
        for name in ("../x", "a/b", "a\\b", "..", "a\n"):
            self.assertEqual(self.upload(name).status_code, 422)
        self.assertEqual(self.upload(days=10).status_code, 422)
        self.assertEqual(self.upload(payload=b"").status_code, 413)
        result = self.client.put("/artifacts/temporary?name=incomplete",
                                 content=b"123", headers={"content-length": "4"})
        self.assertEqual(result.status_code, 400)
        self.assertEqual(list(self.owner.folder.iterdir()), [])
        self.enter_patch("MAX_FILE", 2)
        self.assertEqual(self.upload().status_code, 413)
        self.enter_patch("MAX_TEAM", 2)
        self.assertEqual(self.upload(payload=b"ok").status_code, 201)
        self.assertEqual(self.upload(payload=b"x").status_code, 413)
        self.assertEqual(len(self.items()), 1)
