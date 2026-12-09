import json
import os
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from meetrec import config, summarise


def cfg_for(**summ):
    return config.from_dict({"summarise": {"provider": "openai", "model": "m1", **summ}})


def test_unknown_provider_rejected():
    with pytest.raises(ValueError):
        config.from_dict({"summarise": {"provider": "nope"}})


def test_default_provider_is_ollama():
    assert config.from_dict({}).llm_provider == "ollama"


# ------------------------------------------------------------------ keys
def test_key_file_must_be_private(tmp_path):
    f = tmp_path / "key"
    f.write_text("sk-file\n")
    os.chmod(f, 0o644)
    with pytest.raises(summarise.LLMError, match="chmod 600"):
        summarise.api_key(cfg_for(api_key_file=str(f)))
    os.chmod(f, 0o600)
    assert summarise.api_key(cfg_for(api_key_file=str(f))) == "sk-file"


def test_key_cmd_and_env(monkeypatch):
    assert summarise.api_key(cfg_for(api_key_cmd="echo sk-cmd")) == "sk-cmd"
    with pytest.raises(summarise.LLMError, match="api_key_cmd failed"):
        summarise.api_key(cfg_for(api_key_cmd="false"))
    monkeypatch.setenv("MEETREC_TEST_KEY", "sk-env")
    assert summarise.api_key(cfg_for(api_key_env="MEETREC_TEST_KEY")) == "sk-env"
    monkeypatch.delenv("MEETREC_TEST_KEY")
    with pytest.raises(summarise.LLMError, match="systemd"):
        summarise.api_key(cfg_for(api_key_env="MEETREC_TEST_KEY"))


def test_key_order(tmp_path, monkeypatch):
    f = tmp_path / "key"
    f.write_text("sk-file")
    os.chmod(f, 0o600)
    monkeypatch.setenv("MEETREC_TEST_KEY", "sk-env")
    c = cfg_for(api_key_file=str(f), api_key_cmd="echo sk-cmd", api_key_env="MEETREC_TEST_KEY")
    assert summarise.api_key(c) == "sk-file"
    c = cfg_for(api_key_cmd="echo sk-cmd", api_key_env="MEETREC_TEST_KEY")
    assert summarise.api_key(c) == "sk-cmd"
    assert summarise.api_key(cfg_for()) is None


# ------------------------------------------------------- fake API server
class FakeAPI:
    def __init__(self, replies):
        self.replies = list(replies)  # (status, body)
        self.requests = []
        api = self

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                api.requests.append((self.path, dict(self.headers), body))
                status, reply = api.replies.pop(0)
                data = json.dumps(reply).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *a):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}/v1"

    def close(self):
        self.server.shutdown()


def ok(text):
    return 200, {"choices": [{"message": {"role": "assistant", "content": text}}]}


@pytest.fixture
def fake():
    servers = []

    def make(*replies):
        s = FakeAPI(replies)
        servers.append(s)
        return s
    yield make
    for s in servers:
        s.close()


def test_chat_request_and_reply(fake, monkeypatch):
    api = fake(ok("<think>hmm</think>Minutes here"))
    monkeypatch.setenv("MEETREC_TEST_KEY", "sk-secret")
    c = cfg_for(api_url=api.url + "/", api_key_env="MEETREC_TEST_KEY")
    assert summarise._chat(c, [{"role": "user", "content": "hi"}]) == "Minutes here"
    path, headers, body = api.requests[0]
    assert path == "/v1/chat/completions"
    assert headers["Authorization"] == "Bearer sk-secret"
    assert body == {"model": "m1", "messages": [{"role": "user", "content": "hi"}],
                    "temperature": 0.2}


def test_retry_without_temperature(fake):
    api = fake((400, {"error": {"message": "Unsupported value: 'temperature'"}}), ok("done"))
    c = cfg_for(api_url=api.url)
    assert summarise._chat(c, [{"role": "user", "content": "x"}]) == "done"
    assert "temperature" in api.requests[0][2]
    assert "temperature" not in api.requests[1][2]
    assert "Authorization" not in api.requests[0][1]  # no key configured


@pytest.mark.parametrize("code,hint", [(401, "Check the API key"),
                                       (404, "summarise.api_url and summarise.model")])
def test_errors_have_hints_and_hide_key(fake, monkeypatch, code, hint):
    api = fake((code, {"error": "bad key sk-secret"}))
    monkeypatch.setenv("MEETREC_TEST_KEY", "sk-secret")
    c = cfg_for(api_url=api.url, api_key_env="MEETREC_TEST_KEY")
    with pytest.raises(summarise.LLMError) as e:
        summarise._chat(c, [{"role": "user", "content": "x"}])
    assert hint in str(e.value) and "sk-secret" not in str(e.value)


def test_missing_api_url():
    with pytest.raises(summarise.LLMError, match="api_url"):
        summarise._chat(cfg_for(), [{"role": "user", "content": "x"}])


def test_describe_marks_remote_hosts():
    assert "local server" in summarise.describe(cfg_for(api_url="http://localhost:11434/v1"))
    assert "leaves this machine" in summarise.describe(cfg_for(api_url="https://api.example.com/v1"))
