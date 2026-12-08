"""网页导入必须先通过模板和试跑，并能引用确切的 Git 源码。"""
from importlib.util import find_spec
from pathlib import Path
import shutil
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
