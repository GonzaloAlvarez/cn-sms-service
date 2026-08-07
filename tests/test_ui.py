from tests.conftest import make_event, post_event


def test_index_redirects_to_messages(app_env, client):
    resp = client.get("/", follow_redirects=False)
    assert resp.status_code == 302
    assert resp.headers["location"] == "/messages"


def test_healthz(app_env, client):
    resp = client.get("/healthz")
    assert resp.status_code == 200
    assert resp.text == "ok"


def test_message_list_and_detail(app_env, client):
    post_event(client, make_event(event_id="evt-ui-1", body="first message"))
    resp = client.get("/messages")
    assert resp.status_code == 200
    assert "first message" in resp.text
    detail = client.get("/messages/evt-ui-1")
    assert detail.status_code == 200
    assert "first message" in detail.text
    assert "evt-ui-1" in detail.text


def test_detail_404(app_env, client):
    assert client.get("/messages/no-such-event").status_code == 404


def test_xss_body_escaped(app_env, client):
    payload = "<script>alert('pwned')</script>"
    post_event(client, make_event(event_id="evt-xss", body=payload))
    for path in ("/messages", "/messages/evt-xss"):
        resp = client.get(path)
        assert resp.status_code == 200
        assert "<script>alert" not in resp.text
        assert "&lt;script&gt;alert" in resp.text


def test_search_like(app_env, client):
    post_event(client, make_event(event_id="evt-s1", body="your code is 111222"))
    post_event(client, make_event(event_id="evt-s2", body="lunch at noon?"))
    resp = client.get("/messages", params={"q": "code"})
    assert "111222" in resp.text
    assert "lunch" not in resp.text


def test_search_wildcards_are_literal(app_env, client):
    post_event(client, make_event(event_id="evt-w1", body="100% discount"))
    post_event(client, make_event(event_id="evt-w2", body="nothing here"))
    resp = client.get("/messages", params={"q": "100%"})
    assert "discount" in resp.text
    assert "nothing here" not in resp.text


def test_sender_filter(app_env, client):
    post_event(client, make_event(event_id="evt-f1", sender="+34111111111", body="from alice"))
    post_event(client, make_event(event_id="evt-f2", sender="BANK", body="from bank"))
    resp = client.get("/messages", params={"sender": "BANK"})
    assert "from bank" in resp.text
    assert "from alice" not in resp.text


def test_date_filter(app_env, client):
    post_event(client, make_event(event_id="evt-d1"))  # receivedAt 2026-08-07
    resp = client.get("/messages", params={"date_from": "2026-08-01", "date_to": "2026-08-31"})
    assert "evt-d1" in resp.text
    resp = client.get("/messages", params={"date_to": "2020-01-01"})
    assert "evt-d1" not in resp.text
    assert "0 messages" in resp.text


def test_bad_date_input_degrades(app_env, client):
    post_event(client, make_event(event_id="evt-bd"))
    resp = client.get("/messages", params={"date_from": "not-a-date"})
    assert resp.status_code == 200
    assert "evt-bd" in resp.text


def test_pagination(app_env, client, monkeypatch):
    from app import config

    monkeypatch.setattr(config, "PAGE_SIZE", 2)
    for i in range(5):
        post_event(client, make_event(event_id=f"evt-p{i}", body=f"msg number {i}"))
    page1 = client.get("/messages")
    assert "page 1 / 3" in page1.text
    page3 = client.get("/messages", params={"page": 3})
    assert "page 3 / 3" in page3.text
    # 5 rows, size 2 -> last page has exactly 1
    assert page3.text.count("msg number") == 1


def test_phone_status_shown(app_env, client):
    resp = client.get("/messages")
    assert "phone never seen" in resp.text
    post_event(client, make_event(event_id="evt-st"))
    resp = client.get("/messages")
    assert "phone seen" in resp.text


def test_host_enforcement(app_env, client, monkeypatch):
    from app import config

    monkeypatch.setattr(config, "UI_HOST", "sms.lab.gn.al")
    monkeypatch.setattr(config, "WEBHOOK_HOST", "smsgw.lab.gn.al")
    # UI paths 404 on the webhook host
    resp = client.get("/messages", headers={"Host": "smsgw.lab.gn.al"})
    assert resp.status_code == 404
    # ...but work on the UI host
    resp = client.get("/messages", headers={"Host": "sms.lab.gn.al"})
    assert resp.status_code == 200
    # webhook path 404s on the UI host
    resp = client.post("/v1/webhooks/smsgate", content=b"{}", headers={"Host": "sms.lab.gn.al"})
    assert resp.status_code == 404
    # healthz answers on both
    assert client.get("/healthz", headers={"Host": "sms.lab.gn.al"}).status_code == 200
    assert client.get("/healthz", headers={"Host": "smsgw.lab.gn.al"}).status_code == 200
