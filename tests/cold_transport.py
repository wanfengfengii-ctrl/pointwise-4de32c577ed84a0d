import http.client
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Event, Lock, Thread

from exhibit import decode, encode
from show.runtime import MAX_BODY, Exhibition, request_json
from tests.workflow import Workflow


def make_spare_root(shared, location):
    shared = Path(shared).resolve()
    location = Path(location)
    location.mkdir()
    for name in ("proofs.sqlite3", "programs.sqlite3"):
        (location / name).symlink_to(shared / name)
    return location


class ReplyRelay:
    def __init__(self, target, match, *, drop_reply=False):
        self.target = target
        self.match = match
        self.drop_reply = drop_reply
        self.arrived = Event()
        self.resume = Event()
        self.request = None
        self.reply = None
        self._guard = Lock()

    def __enter__(self):
        relay = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_POST(self):
                relay._forward(self)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = Thread(target=self.server.serve_forever,
                             kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *_exc):
        self.resume.set()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def _hold_first_match(self, path, body, status, reply):
        with self._guard:
            if self.arrived.is_set() or not self.match(path, body):
                return False
            self.request = (path, body)
            self.reply = (status, reply)
            self.arrived.set()
            return True

    def _forward(self, handler):
        try:
            size = int(handler.headers.get("Content-Length", "0"))
            if not 0 < size <= MAX_BODY:
                raise ValueError("Invalid relay request length")
            body = decode(handler.rfile.read(size))
        except ValueError:
            handler.send_error(400)
            return
        try:
            status, reply = request_json(self.target, "POST", handler.path, body)
        except (OSError, http.client.HTTPException):
            status = 503
            reply = {"error": {"code": "relay_unavailable", "message": "Upstream did not reply"}}
        if self._hold_first_match(handler.path, body, status, reply):
            if not self.resume.wait(10) or self.drop_reply:
                handler.close_connection = True
                return
        data = encode(reply).encode("utf-8")
        handler.send_response(status)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(data)))
        handler.end_headers()
        handler.wfile.write(data)


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def main():
    with Workflow() as app:
        app.open([11, 12, 14, 17])
        issued = app.pulse(11)
        app.stack.stop("left")
        spare_root = make_spare_root(app.root, app.root / "spare-transport-test")
        spare = Exhibition(spare_root)
        try:
            port = spare.start("left")
            status, body = request_json(port, "GET", "/local-actual?session=S&beat=11")
            require((status, body["error"]["code"]) == (404, "unknown_actual"),
                    "The spare must start without the old screen history")
            page = app.proofs["A"]["pages"]["left"]
            with ReplyRelay(port, lambda path, _: path == "/opening-install", drop_reply=True) as relay:
                with ThreadPoolExecutor(max_workers=1) as pool:
                    future = pool.submit(request_json, relay.port, "POST", "/opening-install",
                                         {"session": app.session, "page": page})
                    try:
                        require(relay.arrived.wait(5), "The spare did not acknowledge the forwarded request")
                        require(relay.reply[0] == 200, "The spare rejected the forwarded request")
                        require(not future.done(), "The relay released the reply early")
                        status, result = request_json(port, "POST", "/public-pulse", issued["pulse"])
                        require(status == 200 and result == {
                            name: issued["delivery"]["left"][name] for name in ("actual", "report")
                        }, "The independent spare must be able to display its installed opening")
                    finally:
                        relay.resume.set()
                    try:
                        future.result(timeout=5)
                    except http.client.RemoteDisconnected:
                        pass
                    else:
                        raise AssertionError("The test relay must drop the response")
            print(encode({"spare_before": "no_actual", "forwarded": "initialized",
                          "client": "no_reply", "displayed": result["actual"]}))
        finally:
            spare.close()


if __name__ == "__main__":
    main()
