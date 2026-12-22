import ast
import io
import json
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]


class WindowsPolicyContract(unittest.TestCase):
    def test_defaults(self):
        p = json.loads((ROOT / "clients/core/security_policy.yaml").read_text())
        self.assertEqual(p["default_policy"], "deny")
        self.assertIs(p["administrator_access"], False)
        self.assertEqual(p["limits"], dict(max_steps=30, max_retries=3, timeout_seconds=120))
        self.assertEqual(p["privacy"], dict(capture="selected_application", store_prompts=False, store_screenshots=False))

    def test_groups(self):
        p = json.loads((ROOT / "clients/core/security_policy.yaml").read_text())
        for table in ("apps", "actions"):
            names = sum(p[table].values(), [])
            self.assertEqual(len(names), len(set(names)))
        self.assertEqual(set(p["apps"]["ask"]), {"chrome", "code", "excel", "explorer"})
        self.assertTrue({"powershell", "cmd", "regedit", "sechealthui", "bitwarden"} <= set(p["apps"]["block"]))
        self.assertEqual(set(p["actions"]["manual"]), {"enter_otp", "enter_password", "authorize_payment"})
        self.assertEqual(set(p["actions"]["confirm"]), {"delete_file", "send_email", "upload_file", "install_software", "submit_form"})
        self.assertEqual(set(p["actions"]["block"]), {"disable_security_tools", "modify_registry", "extract_credentials",
                                                     "execute_arbitrary_shell_commands", "change_security_permissions"})

    def test_session_log(self):
        # Exercise only the stderr helper without importing optional provider SDKs.
        path = ROOT / "src/freefall/server/session.py"
        module = ast.parse(path.read_text(encoding="utf8"))
        module.body = [n for n in module.body if isinstance(n, ast.FunctionDef) and n.name == "log"]
        stream = io.StringIO()
        ns = {"sys": SimpleNamespace(platform="win32", stderr=stream)}
        exec(compile(module, str(path), "exec"), ns)
        ns["log"]("password=example otp=123456 api_key=test-value")
        self.assertEqual(stream.getvalue(), "Freefall session event (details suppressed)\n")


if __name__ == "__main__":
    unittest.main()
