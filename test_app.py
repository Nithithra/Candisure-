import os, re, tempfile, time, unittest
from app import create_app

class FlowTest(unittest.TestCase):
    def test_full_flow(self):
        app = create_app(os.path.join(tempfile.mkdtemp(), "t.db")); c = app.test_client()
        def token(): return re.search(r'name="csrf" value="(\w+)"', c.get("/login").text).group(1)
        self.assertEqual(c.get("/").status_code, 302)
        r = c.post("/signup", data={"csrf": token(), "email": "a@b.com", "password": "password123", "again": "password123"})
        self.assertEqual(r.headers["Location"], "/")
        t = token()
        r = c.post("/sessions", data={"csrf": t, "name": "Asha <x>", "email": "c@d.com", "title": "Dev & QA"})
        url = r.headers["Location"]
        link = re.search(r'href="/c/([\w-]+)"', c.get(url).text).group(1)
        api = f"/api/c/{link}/"
        self.assertEqual(c.get("/c/" + link).status_code, 200)
        ev = {"id": "e1", "type": "FACE_MISSING"}
        self.assertEqual(c.post(api + "event", json=ev).status_code, 409)
        self.assertEqual(c.post(api + "start", json={}).status_code, 400)
        self.assertEqual(c.post(api + "start", json={"consent": True}).status_code, 200)
        self.assertEqual(c.post(api + "event", json=ev).status_code, 200)
        self.assertEqual(c.post(api + "event", json={**ev, "duration_ms": 2500}).status_code, 200)
        self.assertEqual(c.post(api + "event", json={"id": "e2", "type": "BAD"}).status_code, 400)
        d = c.get(url + "/data").json
        self.assertEqual((len(d["events"]), d["events"][0]["duration_ms"]), (1, 2500))
        self.assertEqual(c.post(api + "speech", json={"id": "s1", "text": "hello <b> & bye"}).status_code, 200)
        self.assertEqual(c.post(api + "event", json={"id": "o1", "type": "OBJECT_DETECTED", "detail": "cell phone"}).status_code, 200)
        self.assertEqual(c.get(url + "/data").json["transcript"][0]["text"], "hello <b> & bye")
        t2 = re.search(r'"X-CSRF": "(\w+)"', c.get(url).text).group(1)
        c.post(url + "/signal", json={"call": "1", "offer": {"sdp": "o"}}, headers={"X-CSRF": t2})
        self.assertEqual(c.post(api + "signal", json={}).json["offer"], {"sdp": "o"})
        c.post(api + "signal", json={"call": "1", "answer": {"sdp": "a"}})
        self.assertEqual(c.post(url + "/signal", json={}, headers={"X-CSRF": t2}).json["answer"], {"sdp": "a"})
        app.transcriber.fn = lambda data: "spoken words"
        self.assertEqual(c.post(api + "audio/a1", data=b"sound").status_code, 202)
        for _ in range(50):
            if len(c.get(url + "/data").json["transcript"]) == 2: break
            time.sleep(0.05)
        self.assertEqual(c.get(url + "/data").json["transcript"][-1]["text"], "spoken words")
        self.assertEqual(c.post(api + "heartbeat", json={}).status_code, 200)
        self.assertEqual(c.post(api + "end", json={}).status_code, 200)
        pdf = c.get(url + "/report.pdf")
        self.assertTrue(pdf.data.startswith(b"%PDF"))
        self.assertEqual(c.post("/sessions", data={}).status_code, 400)
        self.assertEqual(app.test_client().get(url + "/data").status_code, 302)
        o = app.test_client()
        tk = re.search(r'name="csrf" value="(\w+)"', o.get("/signup").text).group(1)
        o.post("/signup", data={"csrf": tk, "email": "new@b.com", "password": "password456", "again": "password456"})
        self.assertEqual(o.get(url + "/data").status_code, 404)  # other recruiters cannot see it

    def test_reset(self):
        import io, contextlib
        app = create_app(os.path.join(tempfile.mkdtemp(), "t.db")); c = app.test_client()
        def post(url, **d):
            d["csrf"] = re.search(r'name="csrf" value="(\w+)"', c.get(url).text).group(1)
            return c.post(url, data=d)
        post("/signup", email="a@b.com", password="oldpassword", again="oldpassword")
        out = io.StringIO()
        with contextlib.redirect_stdout(out): post("/forgot", email="a@b.com")
        path = re.search(r"(/reset/\S+)", out.getvalue()).group(1)
        post(path, password="newpassword", again="newpassword")
        self.assertEqual(c.get(path).status_code, 302)  # link works only once
        self.assertEqual(post("/login", email="a@b.com", password="newpassword").headers["Location"], "/")

if __name__ == "__main__":
    unittest.main()
