from tests.conftest import Api


def test_queue_requires_moderator(api: Api):
    user = api.register()
    assert api.c.get("/v1/moderation/curiosities", headers=user["headers"]).status_code == 403
    assert api.c.get("/v1/moderation/landmarks", headers=user["headers"]).status_code == 403


def test_approve_and_reject_curiosities(api: Api):
    author = api.register()
    mod = api.moderator()
    lid = api.landmark()
    first = api.c.post(f"/v1/landmarks/{lid}/curiosities", headers=author["headers"],
                       json={"text": "Primeira curiosidade enviada."}).json()["id"]
    second = api.c.post(f"/v1/landmarks/{lid}/curiosities", headers=author["headers"],
                        json={"text": "Segunda curiosidade enviada."}).json()["id"]

    queue = api.c.get("/v1/moderation/curiosities", headers=mod["headers"]).json()
    assert [i["id"] for i in queue["items"]] == [first, second], "fila em ordem de chegada"
    assert queue["items"][0]["landmark_name"] == "Marco Teste"

    assert api.c.post(f"/v1/moderation/curiosities/{first}/approve", headers=mod["headers"]).json()["status"] == "approved"
    assert api.c.post(f"/v1/moderation/curiosities/{second}/reject", headers=mod["headers"], json={}).status_code == 422
    r = api.c.post(f"/v1/moderation/curiosities/{second}/reject", headers=mod["headers"],
                   json={"reason": "Sem fonte verificável."})
    assert r.json()["status"] == "rejected" and r.json()["rejection_reason"] == "Sem fonte verificável."

    public = api.c.get(f"/v1/landmarks/{lid}/curiosities", headers=author["headers"]).json()
    assert [i["id"] for i in public["items"]] == [first]
    mine = api.c.get("/v1/users/me/curiosities", headers=author["headers"], params={"status": "rejected"}).json()
    assert mine["items"][0]["rejection_reason"] == "Sem fonte verificável."
    assert api.c.get(f"/v1/moderation/curiosities/{first}/approve", headers=mod["headers"]).status_code == 405


def test_rejected_curiosity_hidden_from_others(api: Api):
    author = api.register()
    other = api.register()
    lid = api.landmark()
    cid = api.curiosity(lid, author_id=author["user"]["id"], status="rejected")
    assert api.c.get(f"/v1/curiosities/{cid}", headers=other["headers"]).status_code == 404
    assert api.c.get(f"/v1/curiosities/{cid}", headers=author["headers"]).status_code == 200


def test_moderation_of_missing_items(api: Api):
    mod = api.moderator()
    for path in ["landmarks", "curiosities"]:
        assert api.c.post(f"/v1/moderation/{path}/000000000000000000000000/approve",
                          headers=mod["headers"]).status_code == 404
        assert api.c.post(f"/v1/moderation/{path}/xyz/approve", headers=mod["headers"]).status_code == 404


def test_deciding_an_already_reviewed_item_returns_409(api: Api):
    """Item 6 da integração com o app: dois moderadores, ou aprovar o que já foi rejeitado."""
    mod = api.moderator()
    lid = api.landmark(status="pending")
    cid = api.curiosity(api.landmark(), status="pending")
    assert api.c.post(f"/v1/moderation/landmarks/{lid}/reject", headers=mod["headers"],
                      json={"reason": "Fora do escopo."}).status_code == 200
    for path, body in [(f"/v1/moderation/landmarks/{lid}/approve", None),
                       (f"/v1/moderation/landmarks/{lid}/reject", {"reason": "De novo."})]:
        r = api.c.post(path, headers=mod["headers"], json=body)
        assert r.status_code == 409 and r.json()["error"]["code"] == "conflict"
    assert api.c.post(f"/v1/moderation/curiosities/{cid}/approve", headers=mod["headers"]).status_code == 200
    r = api.c.post(f"/v1/moderation/curiosities/{cid}/reject", headers=mod["headers"], json={"reason": "Tarde."})
    assert r.status_code == 409 and r.json()["error"]["message"] == "Este item já foi revisado."
    assert api.c.get(f"/v1/curiosities/{cid}", headers=mod["headers"]).json()["status"] == "approved"


def test_rejecting_a_suggested_landmark_rejects_its_initial_curiosity(api: Api):
    """Item 4: a curiosidade enviada no mesmo POST /landmarks não fica pendente presa a um ponto rejeitado."""
    author = api.register()
    mod = api.moderator()
    lid = api.landmark()  # ponto aprovado de outra origem
    other = api.c.post(f"/v1/landmarks/{lid}/curiosities", headers=author["headers"],
                       json={"text": "Curiosidade avulsa, sem relação com a sugestão."}).json()["id"]

    def suggest(name):
        r = api.c.post("/v1/landmarks", headers=author["headers"], json={
            "name": name, "latitude": -22.5, "longitude": -41.9, "category": "igreja",
            "curiosity": "Curiosidade enviada junto com a sugestão.",
        })
        assert r.status_code == 201
        return r.json()["id"]

    rejected, approved = suggest("Será rejeitado"), suggest("Será aprovado")
    r = api.c.post(f"/v1/moderation/landmarks/{rejected}/reject", headers=mod["headers"], json={"reason": "Duplicado."})
    assert r.status_code == 200
    api.c.post(f"/v1/moderation/landmarks/{approved}/approve", headers=mod["headers"])

    mine = {c["landmark_id"]: c for c in api.c.get("/v1/users/me/curiosities", headers=author["headers"]).json()["items"]}
    assert mine[rejected]["status"] == "rejected"
    assert mine[rejected]["rejection_reason"] == "O ponto sugerido foi rejeitado: Duplicado."
    # na aprovação a curiosidade segue para a fila: o moderador precisa ler o texto antes de publicar
    assert mine[approved]["status"] == "pending"
    queue = api.c.get("/v1/moderation/curiosities", headers=mod["headers"]).json()["items"]
    assert {c["landmark_id"] for c in queue} == {approved, lid}
    assert api.c.get(f"/v1/curiosities/{other}", headers=author["headers"]).json()["status"] == "pending"
