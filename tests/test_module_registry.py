"""网页导入必须先通过模板和试跑，并能引用确切的 Git 源码。"""
from importlib.util import find_spec
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from workbench import algorithms, core
from workbench.module_registry import ModuleRegistry, RegistryError


class ModuleRegistryTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.registry = ModuleRegistry(self.root)

    def upload_template(self, task_type, params=None):
        template = self.registry.template(task_type)
        return self.registry.upload(template["filename"], template["source"], task_type, params=params)

    def test_invalid_template_may_be_previewed_but_does_not_run_or_publish(self):
        template = self.registry.template("regression")
        source = template["source"] + "\nprint('extra top level statement')\n"
        draft = self.registry.upload(template["filename"], source, "regression")
        self.assertEqual(draft["source"], source)
        with patch("workbench.module_registry._attempt_smoke") as smoke:
            rejected = self.registry.validate(draft["id"])
        smoke.assert_not_called()
        self.assertEqual(rejected["status"], "draft")
        self.assertEqual([item["status"] for item in rejected["checks"]], ["fail"])
        with self.assertRaises(RegistryError):
            self.registry.confirm(draft["id"])
        self.assertFalse((self.root / "modules.git").exists())

    def test_concurrent_process_cannot_confirm_or_validate_a_draft_during_validation(self):
        draft = self.upload_template("regression")
        with patch("workbench.module_registry._attempt_smoke", return_value="smoke passed"):
            original = self.registry.validate(draft["id"])
        validate = """\
import sys
from unittest.mock import patch
from workbench.module_registry import ModuleRegistry

def smoke(*args):
    print("checking", flush=True)
    sys.stdin.readline()
    return "smoke passed"

with patch("workbench.module_registry._attempt_smoke", side_effect=smoke):
    ModuleRegistry(sys.argv[1]).validate(sys.argv[2], {"alpha": 2.0})
"""
        with subprocess.Popen(
            [sys.executable, "-B", "-c", validate, str(self.root), draft["id"]],
            cwd=Path(__file__).resolve().parents[1],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        ) as worker:
            try:
                self.assertEqual(worker.stdout.readline().strip(), "checking")
                with self.assertRaisesRegex(RegistryError, "另一个进程"):
                    self.registry.confirm(draft["id"], validation_id=original["validation_id"])
                with self.assertRaisesRegex(RegistryError, "另一个进程"):
                    self.registry.validate(draft["id"], {"alpha": 3.0})
            finally:
                _, errors = worker.communicate("\n", timeout=10)
            self.assertEqual(worker.returncode, 0, errors)
        self.assertEqual(self.registry.get_draft(draft["id"])["params"], {"alpha": 2.0})
        with self.assertRaisesRegex(RegistryError, "校验结果已变化"):
            self.registry.confirm(draft["id"], validation_id=original["validation_id"])
        self.assertFalse((self.root / "modules.git").exists())

    @skipUnless(find_spec("sklearn"), "需要 scikit-learn 用于小样本试跑")
    def test_real_synthetic_samples_cover_regression_classification_and_transforms(self):
        for kind in ("regression", "classification", "preprocessing"):
            with self.subTest(kind=kind):
                draft = self.upload_template(kind)
                checked = self.registry.validate(draft["id"])
                self.assertEqual(checked["status"], "validated", checked["checks"])
                self.assertEqual([item["status"] for item in checked["checks"]], ["pass", "pass"])
        self.assertEqual(self.registry.list_modules(), [])
        self.assertFalse((self.root / "modules.git").exists())

    @skipUnless(shutil.which("git") and find_spec("sklearn"), "需要本地 Git 和 scikit-learn")
    def test_confirmation_pins_git_source_and_reuses_commit_for_parameter_changes(self):
        first = self.upload_template("regression", {"alpha": 1.5})
        approved = self.registry.validate(first["id"])
        with patch.object(self.registry, "_commit", side_effect=RegistryError("Git 暂时不可用", 2)):
            with self.assertRaises(RegistryError):
                self.registry.confirm(first["id"], validation_id=approved["validation_id"])
        self.assertEqual(self.registry.get_draft(first["id"])["source"], first["source"])
        self.assertEqual(self.registry.list_modules(), [])
        original = self.registry.confirm(first["id"], validation_id=approved["validation_id"])
        self.assertEqual(self.registry.confirm(first["id"]), original)
        self.assertEqual(self.registry.get_draft(first["id"])["source"], original["source"])
        self.assertNotIn("source", core.read_json(self.root / "drafts" / f"{first['id']}.json"))
        self.assertFalse(self.registry.list_drafts())

        second = self.upload_template("regression", {"alpha": 2.0})
        newer = self.registry.validate(second["id"])
        stale = self.registry.validate(second["id"], {"alpha": 3.0})
        with self.assertRaisesRegex(RegistryError, "校验结果已变化"):
            self.registry.confirm(second["id"], validation_id=newer["validation_id"])
        same_source = self.registry.confirm(second["id"], validation_id=stale["validation_id"])
        self.assertEqual(same_source["git_commit"], original["git_commit"])
        self.assertEqual(same_source["params"], {"alpha": 3.0})
        with self.assertRaises(RegistryError):
            self.registry.run_params(original["id"], {"max_iter": 100})
        with self.registry.source_bundle(first["id"]) as bundle:
            factory, record = algorithms.load_factory(None, bundle, expected=original)
            self.assertEqual(record["git_sha"], original["git_commit"])
            self.assertEqual(factory(params=original["params"], seed=42).alpha, 1.5)
        self.assertFalse(bundle.exists())
