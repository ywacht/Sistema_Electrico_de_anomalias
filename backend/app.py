"""
EcoGrid AI - Plataforma Servidora Backend Principal
Universidad Tecnológica de Calvillo (UTC)
Ingeniería en Tecnologías (7mo Cuatrimestre)

Integra:
- Fundamentos de IA (Patrones de consumo y predicción de picos)
- Minería de Texto (Bitácoras e incidentes)
- Bases de Datos en la Nube (Series de tiempo no relacionales)
- Seguridad Informática (Syslog, SNMP, Protección DoS y Honeypot SCADA/IoT)
- Control de Actuadores ESP32 (Desconexión automatizada de cargas)
"""

import os
import sys
from flask import Flask, request, jsonify, render_template, send_from_directory
from flask_cors import CORS
from dotenv import load_dotenv

# Asegurar path de importación
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from backend.routes.telemetry import telemetry_bp
from backend.routes.actuators import actuators_bp
from backend.routes.text_mining_routes import text_mining_bp
from backend.routes.security_routes import security_bp
from backend.routes.auth_routes import auth_bp
from backend.routes.ingest_routes import ingest_bp
from backend.routes.query_routes import query_bp
from backend.services.load_control import load_control_bp

from security.dos_protection import dos_engine
from security.honeypot_service import honeypot

load_dotenv()


def create_app():
    frontend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "frontend"))
    app = Flask(__name__, static_folder=frontend_dir, static_url_path="")
    CORS(app)

    # -------------------------------------------------------------
    # MIDDLEWARE DE CIBERSEGURIDAD (DOS & HONEYPOT)
    # -------------------------------------------------------------
    @app.before_request
    def security_filter():
        # Use REMOTE_ADDR by default. Only trust X-Forwarded-For when deployed
        # behind a trusted proxy configured to sanitize that header.
        client_ip = request.remote_addr or "127.0.0.1"

        path = request.path

        # 1. Trampa Honeypot: Detección proactiva de intrusos
        if honeypot.is_decoy_path(path):
            # Si la IP ya está baneada, no se vuelve a registrar: de lo contrario un atacante
            # podría seguir golpeando los señuelos (que van antes del filtro DoS) e inundar
            # Syslog, SNMP y la base de datos con eventos repetidos.
            if dos_engine.is_ip_banned(client_ip):
                return jsonify({
                    "status": "BLOCKED",
                    "error": "Security Infrastructure Protection",
                    "reason": "IP Bloqueada por políticas de defensa DoS",
                    "ip": client_ip,
                }), 403

            captured_payload = {}
            if request.method in ["POST", "PUT"]:
                captured_payload = request.get_json(silent=True) or request.form.to_dict()

            honeypot.handle_intrusion_attempt(
                ip=client_ip,
                path=path,
                method=request.method,
                headers=dict(request.headers),
                payload=captured_payload,
            )
            # Retornar interfaz señuelo o respuesta engañosa
            if "json" in request.headers.get("Accept", ""):
                return jsonify({"status": "error", "message": "Access restricted by SCADA security policy"}), 401
            return honeypot.get_decoy_response_html(path), 200

        # 2. Motor de Protección contra Denegación de Servicio (DoS)
        # Excluir rutas de recursos estáticos de pruebas locales excesivas
        if not path.startswith("/static/") and not path.endswith((".css", ".js", ".png", ".ico")):
            allowed, reason, code = dos_engine.check_request(client_ip, path)
            if not allowed:
                return jsonify({
                    "status": "BLOCKED",
                    "error": "Security Infrastructure Protection",
                    "reason": reason,
                    "ip": client_ip,
                }), code

    # -------------------------------------------------------------
    # REGISTRO DE RUTAS API
    # -------------------------------------------------------------
    app.register_blueprint(telemetry_bp)
    app.register_blueprint(actuators_bp)
    app.register_blueprint(text_mining_bp)
    app.register_blueprint(security_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(ingest_bp)
    app.register_blueprint(query_bp)
    app.register_blueprint(load_control_bp)

    # -------------------------------------------------------------
    # RUTAS DE INTERFAZ Y ESTADO
    # -------------------------------------------------------------
    @app.route("/")
    def index():
        return send_from_directory(frontend_dir, "index.html")

    @app.route("/health")
    def health():
        return jsonify({
            "service": "EcoGrid AI Cloud API",
            "institution": "Universidad Tecnológica de Calvillo (UTC)",
            "status": "UP",
            "security": "ENABLED",
        })

    # -------------------------------------------------------------
    # SCHEDULER EN BACKGROUND (BITÁCORAS AUTOMÁTICAS CADA 10 MIN)
    # -------------------------------------------------------------
    if not app.config.get("TESTING"):
        from backend.services.auto_log_service import auto_log_service
        auto_log_service.start_scheduler(app=app, interval_minutes=10)

    return app



if __name__ == "__main__":
    app = create_app()
    port = int(os.getenv("PORT", 5000))
    print("=" * 70)
    print("  ECOGRID AI - SERVIDOR INICIADO EN http://127.0.0.1:5000")
    print("  Asignaturas integradas: 6/6 + Honeypot + ESP32 Nodes")
    print("=" * 70)
    app.run(host="0.0.0.0", port=port, debug=False)