"""Verifica, contra uma API rodando, o contrato que o app Android espera.

Reproduz as chamadas de `frontend/.../core/network/HistApi.kt` (mesmas rotas, mesmo formato
de corpo: login em form-urlencoded, JSON sem campos nulos, token no header também no
WebSocket) e valida cada resposta contra os campos obrigatórios dos DTOs em `Dtos.kt` e do
parser do chat em `ChatProtocol.kt`.

Pré-requisitos: API no ar e dados de exemplo (`python -m app.scripts.seed_dev`).

    python scripts/check_app_contract.py --base http://localhost:8080/v1

Sai com código 1 se alguma verificação obrigatória falhar. Itens marcados como PENDENTE são
recursos combinados com o app (docs/integracao-front-back.md, seção 5) que o backend ainda
não implementa; não fazem o script falhar.
"""
import argparse
import asyncio
import json
import math
import sys
import uuid

import httpx
import websockets

SEED_PASSWORD = "senha-dev-123"
CENTER = (-22.5269, -41.9450)

# ---------------------------------------------------------------- DTOs do app (Dtos.kt)
# campo -> (tipo, obrigatório). Tipos: "str", "num", "int", "bool", "list", ou dict aninhado.
SOURCE = {"name": ("str", True), "url": ("str", False), "license": ("str", False)}
USER = {"id": ("str", True), "name": ("str", True), "last_name": ("str", True),
        "email": ("str", True), "roles": ("list", False)}
TOKEN = {"access_token": ("str", True), "token_type": ("str", False), "expires_in": ("int", False),
         "user": (USER, True)}
LANDMARK = {"id": ("str", True), "name": ("str", True), "description": ("str", False),
            "latitude": ("num", True), "longitude": ("num", True), "category": ("str", False),
            "city": ("str", False), "state": ("str", False), "image_url": ("str", False),
            "source": (SOURCE, False), "status": ("str", True), "rejection_reason": ("str", False),
            "created_by": ("str", False), "curiosity_count": ("int", False), "created_at": ("str", False)}
AUTHOR = {"id": ("str", True), "name": ("str", True)}
CURIOSITY = {"id": ("str", True), "landmark_id": ("str", True), "landmark_name": ("str", False),
             "text": ("str", True), "author": (AUTHOR, False), "source": (SOURCE, False),
             "status": ("str", True), "rejection_reason": ("str", False), "created_at": ("str", True)}
ERROR_ENVELOPE = {"error": ({"code": ("str", True), "message": ("str", True), "details": ("list", False)}, True)}


def page_of(item: dict) -> dict:
    return {"items": ("list", True), "total": ("int", True), "page": ("int", True),
            "page_size": ("int", True), "_item": item}


def validate(value, spec, path="$") -> list[str]:
    """Erros que fariam o kotlinx.serialization falhar (ignoreUnknownKeys = true)."""
    problems = []
    if not isinstance(value, dict):
        return [f"{path}: esperado objeto, veio {type(value).__name__}"]
    for field, rule in spec.items():
        if field == "_item":
            continue
        kind, required = rule
        if field not in value or value[field] is None:
            if required:
                problems.append(f"{path}.{field}: obrigatório e ausente/nulo")
            continue
        v = value[field]
        if isinstance(kind, dict):
            problems += validate(v, kind, f"{path}.{field}")
        elif kind == "str" and not isinstance(v, str):
            problems.append(f"{path}.{field}: esperado texto")
        elif kind == "num" and (isinstance(v, bool) or not isinstance(v, (int, float))):
            problems.append(f"{path}.{field}: esperado número")
        elif kind == "int" and (isinstance(v, bool) or not isinstance(v, int)):
            problems.append(f"{path}.{field}: esperado inteiro")
        elif kind == "list" and not isinstance(v, list):
            problems.append(f"{path}.{field}: esperado lista")
    if "_item" in spec:
        for i, item in enumerate(value.get("items") or []):
            problems += validate(item, spec["_item"], f"{path}.items[{i}]")
    return problems


# ---------------------------------------------------------------- relatório
class Report:
    def __init__(self):
        self.failures = 0
        self.pending = 0

    def check(self, label: str, ok: bool, detail: str = "") -> bool:
        print(f"  {'OK      ' if ok else 'FALHOU  '} {label}{(' — ' + detail) if detail and not ok else ''}")
        if not ok:
            self.failures += 1
        return ok

    def pending_item(self, label: str, detail: str) -> None:
        print(f"  PENDENTE {label} — {detail}")
        self.pending += 1

    def section(self, title: str) -> None:
        print(f"\n== {title}")


def expect(rep: Report, label: str, resp: httpx.Response, status: int, spec=None, code: str | None = None):
    ok = resp.status_code == status
    detail = f"HTTP {resp.status_code}: {resp.text[:200]}"
    body = None
    if ok and resp.content:
        body = resp.json()
        problems = []
        if spec is not None:
            problems = validate(body, spec) if not isinstance(body, list) else \
                [p for i, item in enumerate(body) for p in validate(item, spec, f"$[{i}]")]
        if code is not None:
            problems += validate(body, ERROR_ENVELOPE)
            if body.get("error", {}).get("code") != code:
                problems.append(f"code esperado '{code}', veio '{body.get('error', {}).get('code')}'")
        ok = not problems
        detail = "; ".join(problems)
    rep.check(label, ok, detail)
    return body


def distance_m(a, b) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6_371_008.8 * math.asin(math.sqrt(h))


# ---------------------------------------------------------------- REST
def run_rest(base: str, rep: Report) -> dict:
    c = httpx.Client(base_url=base.rstrip("/") + "/", timeout=15)
    ctx = {}

    def login(email, password=SEED_PASSWORD):
        return c.post("auth/login", data={"username": email, "password": password})

    def auth(tok):
        return {"Authorization": f"Bearer {tok}"}

    rep.section("Autenticação")
    ana = expect(rep, "login (form-urlencoded)", login("seed.ana@example.com"), 200, TOKEN)
    expect(rep, "login com senha errada → 401 invalid_credentials", login("seed.ana@example.com", "errada-123"),
           401, code="invalid_credentials")
    bruno = expect(rep, "login do segundo usuário", login("seed.bruno@example.com"), 200, TOKEN)
    mod = expect(rep, "login do moderador", login("seed.moderador@example.com"), 200, TOKEN)
    rep.check("moderador recebe o papel 'moderator' no login", "moderator" in (mod or {}).get("user", {}).get("roles", []))
    email = f"contrato-{uuid.uuid4().hex[:8]}@example.com"
    reg_body = {"name": "Nova", "last_name": "Pessoa", "email": email, "password": "senha-nova-123"}
    new = expect(rep, "cadastro", c.post("auth/register", json=reg_body), 201, TOKEN)
    expect(rep, "cadastro com email repetido → 409 email_taken", c.post("auth/register", json=reg_body),
           409, code="email_taken")
    r = c.post("auth/register", json={**reg_body, "email": "x" + email, "password": "curta"})
    body = expect(rep, "senha curta → 422 validation_error", r, 422, code="validation_error")
    rep.check("422 traz o campo com erro em details[].field (o app marca o campo)",
              any(d.get("field") == "password" for d in (body or {}).get("error", {}).get("details", [])))
    ah, bh, mh, nh = auth(ana["access_token"]), auth(bruno["access_token"]), auth(mod["access_token"]), \
        auth(new["access_token"])
    ctx.update(ana=ana, bruno=bruno, mod=mod)

    rep.section("Perfil")
    expect(rep, "GET users/me", c.get("users/me", headers=ah), 200, USER)
    expect(rep, "PATCH users/me (nome)", c.patch("users/me", headers=nh, json={"name": "Renomeada", "last_name": "Pessoa"}),
           200, USER)
    expect(rep, "PATCH users/me (email sem senha) → 401 invalid_password (não desloga)",
           c.patch("users/me", headers=nh, json={"email": "y" + email}), 401, code="invalid_password")
    expect(rep, "PATCH users/me (email com senha)",
           c.patch("users/me", headers=nh, json={"email": "y" + email, "current_password": "senha-nova-123"}), 200, USER)
    pw = expect(rep, "POST users/me/password → token novo", c.post("users/me/password", headers=nh, json={
        "current_password": "senha-nova-123", "new_password": "senha-nova-456"}), 200, TOKEN)
    expect(rep, "token antigo depois da troca → 401 session_revoked", c.get("users/me", headers=nh),
           401, code="session_revoked")
    nh = auth(pw["access_token"])
    expect(rep, "token novo funciona", c.get("users/me", headers=nh), 200, USER)

    rep.section("Explorar")
    near = expect(rep, "GET landmarks/nearby (1000 m, limite 200)",
                  c.get("landmarks/nearby", headers=ah, params={"lat": CENTER[0], "lon": CENTER[1], "radius": 1000, "limit": 200}),
                  200, LANDMARK) or []
    rep.check("nearby só traz aprovados", all(x["status"] == "approved" for x in near))
    dists = [distance_m(CENTER, (x["latitude"], x["longitude"])) for x in near]
    rep.check("nearby ordenado do mais perto ao mais longe", dists == sorted(dists))
    rep.check("nearby respeita o raio", all(d <= 1000 + 1 for d in dists), str([round(d) for d in dists]))
    rep.check("chat_available bate com o raio de 200 m",
              all(x.get("chat_available") == (x["distance_m"] <= 200) for x in near))
    wide = expect(rep, "GET landmarks/nearby (raio do mapa, 50 km)",
                  c.get("landmarks/nearby", headers=ah, params={"lat": CENTER[0], "lon": CENTER[1], "radius": 50000, "limit": 200}),
                  200, LANDMARK) or []
    rep.check("raio de 50 km inclui pontos distantes", len(wide) > len(near))
    center = next((x for x in near if x["name"].startswith("Marco de Exemplo")), None)
    rep.check("ponto central do seed encontrado", center is not None)
    if not center:
        return ctx
    ctx["center"] = center
    expect(rep, "GET landmarks/{id}", c.get(f"landmarks/{center['id']}", headers=ah), 200, LANDMARK)
    curs = expect(rep, "GET landmarks/{id}/curiosities", c.get(
        f"landmarks/{center['id']}/curiosities", headers=ah, params={"page": 1, "page_size": 20}), 200, page_of(CURIOSITY))
    items = (curs or {}).get("items", [])
    rep.check("lista pública só com aprovadas", items and all(i["status"] == "approved" for i in items))
    rep.check("curiosidade importada vem sem autor e com fonte",
              any(i.get("author") is None and i.get("source") for i in items))
    rep.check("curiosidade de usuária vem com o nome dela", any((i.get("author") or {}).get("name") == "Ana Exemplo" for i in items))
    expect(rep, "id inexistente → 404 not_found", c.get("landmarks/000000000000000000000000", headers=ah),
           404, code="not_found")

    rep.section("Contribuições")
    body = {"name": "Sugestão do contrato", "latitude": CENTER[0] + 0.001, "longitude": CENTER[1],
            "description": "Criada pelo verificador de contrato.", "category": "igreja",
            "curiosity": "Curiosidade enviada junto com a sugestão do ponto."}
    lm = expect(rep, "POST landmarks (sugestão de usuária) → pendente", c.post("landmarks", headers=ah, json=body), 201, LANDMARK)
    rep.check("sugestão entra como 'pending'", (lm or {}).get("status") == "pending")
    cur = expect(rep, "POST landmarks/{id}/curiosities → pendente", c.post(
        f"landmarks/{center['id']}/curiosities", headers=ah, json={"text": "Curiosidade nova do verificador de contrato."}),
        201, CURIOSITY)
    rep.check("curiosidade entra como 'pending' e com a autora do token",
              (cur or {}).get("status") == "pending" and (cur or {}).get("author", {}).get("id") == ana["user"]["id"])
    mine_l = expect(rep, "GET users/me/landmarks", c.get("users/me/landmarks", headers=ah, params={"page": 1, "page_size": 20}),
                    200, page_of(LANDMARK))
    rep.check("minhas sugestões trazem pendente e rejeitada",
              {"pending", "rejected"} <= {i["status"] for i in (mine_l or {}).get("items", [])})
    mine_c = expect(rep, "GET users/me/curiosities", c.get("users/me/curiosities", headers=ah, params={"page": 1, "page_size": 20}),
                    200, page_of(CURIOSITY))
    rejected = [i for i in (mine_c or {}).get("items", []) if i["status"] == "rejected"]
    rep.check("curiosidade rejeitada traz o motivo para a autora", bool(rejected) and bool(rejected[0].get("rejection_reason")))
    expect(rep, "GET curiosities/{id} (própria pendente)", c.get(f"curiosities/{cur['id']}", headers=ah), 200, CURIOSITY)
    expect(rep, "GET curiosities/{id} pendente de outra pessoa → 404", c.get(f"curiosities/{cur['id']}", headers=bh),
           404, code="not_found")
    expect(rep, "DELETE curiosities/{id} pendente de outra pessoa → 404 (não revela que existe)",
           c.delete(f"curiosities/{cur['id']}", headers=bh), 404, code="not_found")
    anas_approved = next(i for i in items if (i.get("author") or {}).get("id") == ana["user"]["id"])
    expect(rep, "DELETE curiosities/{id} aprovada de outra pessoa → 403",
           c.delete(f"curiosities/{anas_approved['id']}", headers=bh), 403, code="forbidden")
    expect(rep, "DELETE curiosities/{id} (própria) → 204", c.delete(f"curiosities/{cur['id']}", headers=ah), 204)
    r = c.post("landmarks", headers=ah, json={**body, "name": "Categoria inválida", "category": "castelo-voador"})
    if r.status_code == 422:
        rep.check("categoria fora da lista → 422", True)
    else:
        rep.pending_item("validação de categoria (item 3)", f"categoria inválida aceita com HTTP {r.status_code}")
        if r.status_code == 201:
            c.delete(f"landmarks/{r.json()['id']}", headers=ah)

    rep.section("Moderação")
    expect(rep, "fila de moderação para usuário comum → 403", c.get("moderation/curiosities", headers=ah,
           params={"status": "pending", "page": 1, "page_size": 20}), 403, code="forbidden")
    ql = expect(rep, "GET moderation/landmarks?status=pending", c.get("moderation/landmarks", headers=mh, params={
        "status": "pending", "page": 1, "page_size": 20}), 200, page_of(LANDMARK))
    rep.check("fila de pontos traz created_at (o app mostra a data)",
              all(i.get("created_at") for i in (ql or {}).get("items", [])))
    qc = expect(rep, "GET moderation/curiosities?status=pending", c.get("moderation/curiosities", headers=mh, params={
        "status": "pending", "page": 1, "page_size": 20}), 200, page_of(CURIOSITY))
    rep.check("fila de curiosidades traz landmark_name", all(i.get("landmark_name") for i in (qc or {}).get("items", [])))
    expect(rep, "POST moderation/landmarks/{id}/approve", c.post(f"moderation/landmarks/{lm['id']}/approve", headers=mh),
           200, LANDMARK)
    target = next(i for i in qc["items"] if i["text"].startswith("[Exemplo] Curiosidade aguardando"))
    expect(rep, "POST moderation/curiosities/{id}/reject com motivo", c.post(
        f"moderation/curiosities/{target['id']}/reject", headers=mh, json={"reason": "Rejeitada pelo verificador."}),
        200, CURIOSITY)
    expect(rep, "rejeitar sem motivo → 422", c.post(f"moderation/curiosities/{target['id']}/reject", headers=mh, json={}),
           422, code="validation_error")
    r = c.post(f"moderation/landmarks/{lm['id']}/approve", headers=mh)
    if r.status_code == 409:
        rep.check("decidir item já decidido → 409 conflict", True)
    else:
        rep.pending_item("409 ao decidir item já decidido (item 6)", f"respondeu HTTP {r.status_code}")
    rej = c.post("landmarks", headers=ah, json={**body, "name": "Sugestão para rejeitar"}).json()
    c.post(f"moderation/landmarks/{rej['id']}/reject", headers=mh, json={"reason": "Teste do verificador."})
    mine = c.get("users/me/curiosities", headers=ah, params={"page": 1, "page_size": 100}).json()["items"]
    sent_with = [i for i in mine if i["landmark_id"] == rej["id"]]
    if sent_with and sent_with[0]["status"] == "rejected":
        rep.check("rejeitar o ponto rejeita a curiosidade enviada junto (item 4)", True)
    else:
        rep.pending_item("curiosidade enviada com o ponto segue a rejeição do ponto (item 4)",
                         f"status: {sent_with[0]['status'] if sent_with else 'não encontrada'}")
    c.delete(f"landmarks/{rej['id']}", headers=auth(login("seed.admin@example.com").json()["access_token"]))
    expect(rep, "DELETE landmarks/{id} aprovado por usuária comum → 403", c.delete(f"landmarks/{lm['id']}", headers=ah),
           403, code="forbidden")
    admin = login("seed.admin@example.com").json()
    expect(rep, "limpeza: admin apaga o ponto de teste", c.delete(f"landmarks/{lm['id']}", headers=auth(admin["access_token"])), 204)
    lm2 = c.post("landmarks", headers=ah, json={**body, "name": "Sugestão para apagar"}).json()
    expect(rep, "DELETE landmarks/{id} (própria sugestão pendente) → 204", c.delete(f"landmarks/{lm2['id']}", headers=ah), 204)

    rep.section("Encerramento de conta e sessão")
    r = c.request("DELETE", "users/me", headers=nh, json={"password": "errada-000"})
    expect(rep, "DELETE users/me com senha errada → 401 invalid_password (não desloga)", r, 401, code="invalid_password")
    expect(rep, "DELETE users/me com corpo {password} → 204",
           c.request("DELETE", "users/me", headers=nh, json={"password": "senha-nova-456"}), 204)
    expect(rep, "login da conta excluída → 401", c.post("auth/login", data={"username": "y" + email, "password": "senha-nova-456"}),
           401, code="invalid_credentials")
    tmp = c.post("auth/register", json={**reg_body, "email": "z" + email}).json()
    th = auth(tmp["access_token"])
    expect(rep, "POST auth/logout (token explícito no header) → 2xx", c.post("auth/logout", headers=th), 200)
    expect(rep, "token depois do logout → 401 session_revoked", c.get("users/me", headers=th), 401, code="session_revoked")
    expect(rep, "token inválido → 401 unauthorized", c.get("users/me", headers=auth("lixo")), 401, code="unauthorized")
    return ctx


# ---------------------------------------------------------------- WebSocket (ChatProtocol.kt)
def ws_url(base: str, landmark_id: str, lat=None, lon=None) -> str:
    url = base.replace("https://", "wss://").replace("http://", "ws://").rstrip("/") + f"/chat/{landmark_id}"
    return url + (f"?lat={lat}&lon={lon}" if lat is not None else "")


async def recv(ws, timeout=5):
    return json.loads(await asyncio.wait_for(ws.recv(), timeout))


async def recv_type(ws, kind, timeout=5):
    while True:
        event = await recv(ws, timeout)
        if event.get("type") == kind:
            return event


def welcome_ok(ev) -> list[str]:
    problems = []
    for key in ("room",):
        if not isinstance(ev.get(key), str):
            problems.append(key)
    if not isinstance((ev.get("landmark") or {}).get("name"), str):
        problems.append("landmark.name")
    if not all(isinstance((ev.get("user") or {}).get(k), str) for k in ("id", "name")):
        problems.append("user.id/name")
    for key in ("join_radius_m", "leave_radius_m", "max_message_length"):
        if not isinstance(ev.get(key), int):
            problems.append(key)
    return problems


async def expect_close(rep, label, url, token, error_code, close_code):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        async with websockets.connect(url, additional_headers=headers) as ws:
            ev = await recv(ws)
            try:
                await asyncio.wait_for(ws.recv(), 5)
                got = None
            except websockets.ConnectionClosed as exc:
                got = exc.rcvd.code if exc.rcvd else None
            rep.check(label, ev.get("type") == "error" and ev.get("code") == error_code and got == close_code,
                      f"evento {ev}, fechamento {got}")
    except Exception as exc:  # noqa: BLE001
        rep.check(label, False, repr(exc))


async def run_ws(base: str, rep: Report, ctx: dict) -> None:
    rep.section("Chat (WebSocket)")
    center, ana, bruno = ctx["center"], ctx["ana"], ctx["bruno"]
    lat, lon = center["latitude"], center["longitude"]
    url = ws_url(base, center["id"], lat, lon)
    ha = {"Authorization": f"Bearer {ana['access_token']}"}
    hb = {"Authorization": f"Bearer {bruno['access_token']}"}

    async with websockets.connect(url, additional_headers=ha) as wa:
        welcome = await recv(wa)
        problems = welcome_ok(welcome) if welcome.get("type") == "welcome" else ["não é welcome"]
        rep.check("welcome com os campos que o app lê", not problems, ", ".join(problems))
        if "member_count" not in welcome:
            rep.pending_item("member_count no welcome/presence (item 1)", "campo ausente; o app esconde o contador")
        await recv_type(wa, "presence")
        async with websockets.connect(url, additional_headers=hb) as wb:
            await recv_type(wb, "welcome")
            joined = await recv_type(wa, "presence")
            rep.check("presence 'join' de outra pessoa", joined.get("event") == "join"
                      and joined["user"]["name"] == "Bruno Exemplo")
            await wa.send(json.dumps({"type": "message", "text": "Olá do verificador"}))
            got_b = await recv_type(wb, "message")
            got_a = await recv_type(wa, "message")
            rep.check("mensagem chega às duas pessoas com remetente do token",
                      got_a["id"] == got_b["id"] and got_b["user"]["id"] == ana["user"]["id"])
            rep.check("sent_at em ISO 8601 com fuso (OffsetDateTime.parse)",
                      got_b["sent_at"].endswith("+00:00"), got_b["sent_at"])
            await wb.send(json.dumps({"type": "ping"}))
            rep.check("ping → pong", (await recv_type(wb, "pong")) == {"type": "pong"})
            await wb.send(json.dumps({"type": "location", "lat": lat + 0.0005, "lon": lon}))
            await wb.send(json.dumps({"type": "ping"}))
            rep.check("location dentro da folga mantém a conexão", (await recv_type(wb, "pong")) == {"type": "pong"})
        left = await recv_type(wa, "presence")
        rep.check("presence 'leave' quando a outra pessoa sai", left.get("event") == "leave")
        await wa.send(json.dumps({"type": "location", "lat": lat + 0.004, "lon": lon}))
        err = await recv(wa)
        try:
            await asyncio.wait_for(wa.recv(), 5)
            code = None
        except websockets.ConnectionClosed as exc:
            code = exc.rcvd.code if exc.rcvd else None
        rep.check("afastar-se além de 300 m → error out_of_range + fechamento 4403",
                  err.get("code") == "out_of_range" and code == 4403, f"{err} / {code}")

    await expect_close(rep, "sem token → 4401", ws_url(base, center["id"], lat, lon), None, "unauthorized", 4401)
    await expect_close(rep, "token inválido → 4401", ws_url(base, center["id"], lat, lon), "lixo", "unauthorized", 4401)
    await expect_close(rep, "sem lat/lon → 4400", ws_url(base, center["id"]), ana["access_token"], "invalid_location", 4400)
    await expect_close(rep, "longe do ponto ao entrar → 4403", ws_url(base, center["id"], lat + 0.01, lon),
                       ana["access_token"], "out_of_range", 4403)
    await expect_close(rep, "ponto inexistente → 4404", ws_url(base, "000000000000000000000000", lat, lon),
                       ana["access_token"], "not_found", 4404)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", default="http://localhost:8080/v1")
    args = parser.parse_args()
    rep = Report()
    ctx = run_rest(args.base, rep)
    if "center" in ctx:
        asyncio.run(run_ws(args.base, rep, ctx))
    print(f"\nResultado: {rep.failures} falha(s), {rep.pending} item(ns) pendente(s) do backend.")
    sys.exit(1 if rep.failures else 0)


if __name__ == "__main__":
    main()
