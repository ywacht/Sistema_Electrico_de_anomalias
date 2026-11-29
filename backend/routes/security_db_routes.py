"""
EcoGrid AI - Consulta de eventos de seguridad y sesiones desde la BD real del servidor.

Lee con el mismo repositorio (db_repo) que usa el backend para escribir, así que muestra
exactamente lo que el servidor guardó, sea en MongoDB o en el fallback SQLite.
Usa el prefijo /api/security/db para no chocar con las rutas de security_routes.py.
"""

from flask import Blueprint, jsonify, request

try:
    from database import db_repo
except ImportError:
    from backend.database import db_repo

security_db_bp = Blueprint("security_db", __name__, url_prefix="/api/security/db")


def _limit(default=50):
    try:
        return max(1, min(int(request.args.get("limit", default)), 500))
    except ValueError:
        return default


@security_db_bp.route("/status", methods=["GET"])
def db_status():
    """Indica en qué almacén escribe el servidor (nunca expone la URI)."""
    return jsonify({
        "mode": "mongo" if db_repo.use_mongo else "sqlite",
        "mongo_uri_defined": bool(db_repo.mongo_uri),
        "db_name": db_repo.db_name if db_repo.use_mongo else None,
        "sqlite_path": None if db_repo.use_mongo else db_repo.local_db_path,
    })


@security_db_bp.route("/events", methods=["GET"])
def db_events():
    """Eventos de seguridad (honeypot, etc.) guardados en la BD, más recientes primero."""
    events = db_repo.query_security_events(limit=_limit())
    return jsonify({"data": events, "total_records": len(events)})


@security_db_bp.route("/sessions", methods=["GET"])
def db_sessions():
    """Historial de inicios de sesión guardados en la BD."""
    sessions = db_repo.query_sessions(limit=_limit())
    return jsonify({"data": sessions, "total_records": len(sessions)})
