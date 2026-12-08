"""Stage 2 mutations require an enabled workspace and the local origin."""

import json
from http.client import HTTPConnection
from threading import Thread
from unittest import TestCase
from unittest.mock import Mock, patch

from frontend import server


class Stage2HttpTests(TestCase):
    def setUp(self):
        self.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.thread = Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.thread.join, 2)
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.origin = f"http://127.0.0.1:{self.httpd.server_port}"

    def request(self, method, suffix="", *, body=None, headers=None):
        conn = HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=5)
        try:
            conn.request(method, f"/api/workbench/stage2{suffix}", body, headers or {})
            response = conn.getresponse()
            return response.status, json.loads(response.read())
        finally:
            conn.close()

    def test_disabled_by_default(self):
        headers = {"Content-Type": "application/json", "Origin": self.origin}
        with patch.object(server, "STAGE2", None):
            self.assertEqual(self.request("GET"), (200, {
                "ready": False, "error": "第 2 阶段尚未为本机服务启用。",
            }))
            self.assertEqual(self.request("POST", "/confirm", body="{}", headers=headers)[0], 405)

    def test_only_local_application_can_submit_json(self):
        workspace = Mock()
        workspace.catalog.return_value = {"ready": True}
        workspace.dispatch.return_value = {"module": {"id": "confirmed"}}
        document = json.dumps({"draft_id": "draft", "validation_id": "receipt"})
        with patch.object(server, "STAGE2", workspace):
            self.assertEqual(self.request("GET"), (200, {"ready": True}))
            self.assertEqual(self.request("POST", "/confirm", body=document)[0], 403)
            self.assertEqual(self.request("POST", "/confirm", body=document,
                                         headers={"Origin": "https://other.example"})[0], 403)
            local = {"Origin": self.origin, "Content-Type": "application/json"}
            self.assertEqual(self.request("POST", "/confirm", body="[]", headers=local)[0], 400)
            self.assertEqual(self.request("POST", "/confirm?path=other", body=document, headers=local)[0], 405)
            workspace.dispatch.assert_not_called()
            self.assertEqual(self.request("POST", "/confirm", body=document, headers=local),
                             (200, {"module": {"id": "confirmed"}}))
            workspace.dispatch.assert_called_once_with("confirm", json.loads(document))
