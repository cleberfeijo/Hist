"""Popula o banco com dados de EXEMPLO para desenvolvimento e testes do app.

Uso (dentro do container da API):
    python -m app.scripts.seed_dev            # cria/atualiza os dados de exemplo
    python -m app.scripts.seed_dev --reset    # apaga só os dados de exemplo

- Recusa rodar com ENV=production.
- Idempotente: rodar de novo não duplica nada.
- Todo conteúdo criado aqui tem `source.name = "seed-dev"` (pontos e curiosidades) ou email
  `seed.*@example.com` (usuários), para ser identificado e removido sem tocar em dados reais.
- Os textos são marcados como exemplo e as coordenadas são aproximadas: servem para testar o
  app, não como informação histórica.

Contas criadas (senha de todas: SEED_PASSWORD abaixo):
    seed.admin@example.com      admin
    seed.moderador@example.com  moderador
    seed.ana@example.com        usuária comum (autora das sugestões pendentes/rejeitadas)
    seed.bruno@example.com      usuário comum (para testar o chat com duas pessoas)
"""
import argparse
import asyncio
import math
import sys

from pymongo import ReturnDocument
from pymongo.asynchronous.database import AsyncDatabase

from app.core.config import get_settings
from app.core.security import hash_password
from app.db import mongo
from app.models.user import Role
from app.repositories.common import geo_point, utcnow

SEED_SOURCE = "seed-dev"
SEED_PASSWORD = "senha-dev-123"

# Centro padrão do app (core/model/Constants.kt: RIO_DAS_OSTRAS).
CENTER_LAT, CENTER_LON = -22.5269, -41.9450

USERS = [
    ("seed.admin@example.com", "Admin", "Hist", [Role.USER, Role.ADMIN]),
    ("seed.moderador@example.com", "Mário", "Moderador", [Role.USER, Role.MODERATOR]),
    ("seed.ana@example.com", "Ana", "Exemplo", [Role.USER]),
    ("seed.bruno@example.com", "Bruno", "Exemplo", [Role.USER]),
]


def offset(north_m: float, east_m: float) -> tuple[float, float]:
    """Coordenada deslocada do centro em metros (aproximação plana, suficiente para testes)."""
    lat = CENTER_LAT + north_m / 111_320
    lon = CENTER_LON + east_m / (111_320 * math.cos(math.radians(CENTER_LAT)))
    return round(lat, 7), round(lon, 7)


# (chave, nome, categoria, deslocamento norte/leste em metros, status, autor, motivo de rejeição)
LANDMARKS = [
    ("centro", "Marco de Exemplo — Centro", "monumento", (0, 0), "approved", None, None),
    ("igreja", "Igreja de Exemplo", "igreja", (70, 70), "approved", None, None),
    ("museu", "Museu de Exemplo", "museu", (-120, 90), "approved", None, None),
    ("praca", "Praça de Exemplo", "praca", (350, -200), "approved", None, None),
    ("farol", "Farol de Exemplo", "monumento", (-900, 1200), "approved", None, None),
    ("estacao", "Estação Ferroviária de Exemplo", "ferrovia", (2500, -3000), "approved", None, None),
    ("sugestao", "Casarão Sugerido (pendente)", "edificio_historico", (150, -60), "pending",
     "seed.ana@example.com", None),
    ("rejeitado", "Ponto Rejeitado de Exemplo", "outro", (200, 200), "rejected",
     "seed.ana@example.com", "Exemplo de rejeição: localização não confere."),
]

# (ponto, texto, status, autor, motivo de rejeição)
CURIOSITIES = [
    ("centro", "[Exemplo] Curiosidade importada para testar a lista do ponto central.", "approved", None, None),
    ("centro", "[Exemplo] Segunda curiosidade, enviada por uma usuária e já aprovada.", "approved",
     "seed.ana@example.com", None),
    ("centro", "[Exemplo] Curiosidade aguardando moderação na fila.", "pending", "seed.bruno@example.com", None),
    ("igreja", "[Exemplo] Curiosidade sobre a igreja de exemplo, para o detalhe do ponto.", "approved", None, None),
    ("museu", "[Exemplo] Curiosidade sobre o museu de exemplo.", "approved", None, None),
    ("museu", "[Exemplo] Curiosidade rejeitada, visível só para a autora.", "rejected",
     "seed.ana@example.com", "Exemplo de rejeição: sem fonte."),
    ("sugestao", "[Exemplo] Curiosidade enviada junto com a sugestão de ponto.", "pending",
     "seed.ana@example.com", None),
]


async def reset(db: AsyncDatabase) -> None:
    landmark_ids = [d["_id"] async for d in db.landmarks.find({"source.name": SEED_SOURCE}, {"_id": 1})]
    await db.curiosities.delete_many({"$or": [
        {"source.name": SEED_SOURCE},
        {"landmark_id": {"$in": landmark_ids}},
    ]})
    await db.landmarks.delete_many({"_id": {"$in": landmark_ids}})
    await db.users.delete_many({"email": {"$regex": r"^seed\.[a-z]+@example\.com$"}})
    print("Dados de exemplo removidos.")


async def seed(db: AsyncDatabase) -> None:
    now = utcnow()
    users: dict[str, object] = {}
    for email, name, last_name, roles in USERS:
        result = await db.users.find_one_and_update(
            {"email": email},
            {
                "$setOnInsert": {
                    "name": name, "last_name": last_name, "email": email,
                    "password_hash": hash_password(SEED_PASSWORD),
                    "roles": sorted(r.value for r in roles), "plan": "free",
                    "is_active": True, "token_version": 0, "created_at": now, "updated_at": now,
                },
            },
            upsert=True, return_document=ReturnDocument.AFTER,
        )
        users[email] = result["_id"]

    landmarks: dict[str, object] = {}
    for key, name, category, (north, east), status, author, reason in LANDMARKS:
        lat, lon = offset(north, east)
        doc = {
            "name": name,
            "description": f"[Dados de exemplo] {name}. Coordenadas aproximadas, apenas para testes.",
            "location": geo_point(lat, lon),
            "category": category,
            "city": "Rio das Ostras",
            "state": "RJ",
            "country": "BR",
            "image_url": None,
            "source": {"name": SEED_SOURCE, "external_id": key, "license": None, "url": None},
            "status": status,
            "rejection_reason": reason,
            "created_by": users.get(author),
            "updated_at": now,
        }
        result = await db.landmarks.find_one_and_update(
            {"source.name": SEED_SOURCE, "source.external_id": key},
            {"$set": doc, "$setOnInsert": {"created_at": now}},
            upsert=True, return_document=ReturnDocument.AFTER,
        )
        landmarks[key] = result["_id"]

    for index, (key, text, status, author, reason) in enumerate(CURIOSITIES):
        author_id = users.get(author)
        source = None if author_id else {"name": SEED_SOURCE, "url": None, "license": None}
        await db.curiosities.update_one(
            {"seed_key": f"{SEED_SOURCE}:{index}"},
            {
                "$set": {
                    "landmark_id": landmarks[key], "text": text, "author_id": author_id,
                    "source": source, "status": status, "rejection_reason": reason, "updated_at": now,
                },
                "$setOnInsert": {"created_at": now},
            },
            upsert=True,
        )

    print(f"Dados de exemplo prontos: {len(USERS)} usuários, {len(LANDMARKS)} pontos, "
          f"{len(CURIOSITIES)} curiosidades. Senha das contas: {SEED_PASSWORD}")
    print(f"Centro dos pontos: {CENTER_LAT}, {CENTER_LON} (o mesmo centro padrão do app).")


async def main() -> None:
    parser = argparse.ArgumentParser(description="Dados de exemplo para desenvolvimento.")
    parser.add_argument("--reset", action="store_true", help="apaga apenas os dados de exemplo")
    args = parser.parse_args()

    if get_settings().is_production:
        sys.exit("seed_dev não roda com ENV=production.")
    db = await mongo.connect()
    try:
        await (reset(db) if args.reset else seed(db))
    finally:
        await mongo.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
