"""Who may edit an album on the family website: viewers and editors."""

from __future__ import annotations

from tests.test_share_publish import H, _album, _connect, _ids, _wait, client, fake  # noqa: F401  (fixtures)


def test_people_have_a_role(client):
    ids = _ids(client)
    album = client.post("/api/albums", json={"name": "Lake", "photo_ids": ids[:2]}, headers=H).json()
    r = client.put(f"/api/albums/{album['id']}/people", json={"people": [
        {"email": "Amy@Example.com", "name": "Amy", "role": "editor"},
        {"email": "bob@example.com"},
    ]}, headers=H)
    assert r.status_code == 200, r.text
    people = {p["email"]: p for p in r.json()["shared_with"]}
    assert people["amy@example.com"]["role"] == "editor"
    assert people["bob@example.com"]["role"] == "viewer"
    listed = next(a for a in client.get("/api/albums").json()["albums"] if a["id"] == album["id"])
    assert (listed["people"], listed["editors"]) == (2, 1)

    bad = client.put(f"/api/albums/{album['id']}/people",
                     json={"people": [{"email": "amy@example.com", "role": "owner"}]}, headers=H)
    assert bad.status_code == 400
    assert {p["email"] for p in client.get(f"/api/albums/{album['id']}").json()["shared_with"]} == {
        "amy@example.com", "bob@example.com"}


def test_editors_go_to_the_website(client, fake):
    _connect(client, fake)
    ids = _ids(client)
    lake = _album(client, "Lake", ids[:2], [{"email": "amy@example.com", "role": "editor"},
                                             {"email": "bob@example.com"}])
    assert _wait(client, client.post(f"/api/albums/{lake}/publish", json={}, headers=H).json()["job_id"])["status"] == "done"
    (entry,) = fake.acl().values()
    assert entry["editors"] == ["amy@example.com"]
    # The owner sees every album, but edits on the computer, not the website, unless marked.
    assert "dad@example.com" in entry["emails"] and "dad@example.com" not in entry["editors"]

    # Changing a role is a change the website doesn't have yet.
    client.put(f"/api/albums/{lake}/people", json={"people": [{"email": "amy@example.com"},
                                                              {"email": "bob@example.com", "role": "editor"}]}, headers=H)
    assert client.get("/api/share").json()["albums"][str(lake)]["state"] == "changed"
    _wait(client, client.post("/api/share/publish", headers=H).json()["job_id"])
    (entry,) = fake.acl().values()
    assert entry["editors"] == ["bob@example.com"]
