"""
EcoGrid AI - Pruebas Unitarias para Generación Automática de Bitácoras
Asignatura: Minería de Texto (IA)
Universidad Tecnológica de Calvillo (UTC)
"""

import time
import unittest
from backend.app import create_app
from backend.database import db_repo
from backend.services.ai_service import ai_service
from backend.services.disconnection_service import disconnection_service
from backend.services.auto_log_service import auto_log_service
from ai_engine.models.text_mining_classifier import SEVERITY_LEVELS, get_recommended_action


class TestAutoLogService(unittest.TestCase):
    def setUp(self):
        self.app = create_app()
        self.app.config["TESTING"] = True
        self.client = self.app.test_client()

        # Restablecer estado de relés y enfriamiento de eventos para pruebas limpias
        disconnection_service.set_relay_state("esp32_sensor_01", 1, reason="Test setup")
        disconnection_service.set_relay_state("esp32_sensor_02", 1, reason="Test setup")
        auto_log_service._last_event_timestamps.clear()

    def test_periodic_log_generation(self):
        """Verifica que la bitácora periódica redacta, clasifica y almacena el estado por nodo."""
        # 1. Inyectar telemetría reciente para dos nodos distintos
        self.client.post("/api/telemetry", json={"device_id": "esp32_test_node_01", "current": 0.7, "relay_state": 1})
        self.client.post("/api/telemetry", json={"device_id": "esp32_test_node_02", "current": 0.8, "relay_state": 1})

        # 2. Ejecutar generación periódica
        generated = auto_log_service.generate_periodic_logs(window_minutes=10)
        self.assertTrue(len(generated) >= 2, "Debe generar bitácoras para los nodos con telemetría")

        devices_found = [g.get("device_id") for g in generated]
        self.assertIn("esp32_test_node_01", devices_found)
        self.assertIn("esp32_test_node_02", devices_found)

        # 3. Validar consistencia de severidad (Crítico / Moderado / Leve)
        for g in generated:
            sev = g["predicted_severity"]
            self.assertIn(sev, SEVERITY_LEVELS, f"Severidad {sev} fuera de la escala acordada")
            self.assertEqual(g["action_taken"], get_recommended_action(sev))
            self.assertEqual(g["trigger"], "periodico")

        # 4. Validar persistencia en db_repo y consulta desde /api/text-mining/logs
        res = self.client.get("/api/text-mining/logs?limit=10")
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        log_texts = [l["log_text"] for l in data.get("logs", [])]

        found = any("esp32_test_node_01" in t for t in log_texts)
        self.assertTrue(found, "La bitácora periódica debe persistirse y consultarse en /api/text-mining/logs")

    def test_critical_event_on_overload_telemetry(self):
        """Verifica que un evento de sobrecarga severa genera bitácora crítica instantáneamente."""
        disconnection_service.set_relay_state("esp32_test_overload", 1, reason="Init")

        # Inyectar telemetría crítica de sobrecarga (42A)
        res = self.client.post("/api/telemetry", json={
            "device_id": "esp32_test_overload",
            "current": 42.0,
            "relay_state": 1,
        })
        self.assertEqual(res.status_code, 201)
        data = res.get_json()

        # El relé debió desconectarse automáticamente
        self.assertEqual(data["relay_state"], 0)
        self.assertTrue(data["should_disconnect"])

        # Verificar que la bitácora automática de evento crítico se generó en la base de datos
        logs = db_repo.query_incident_logs(limit=10)
        crit_logs = [
            l for l in logs
            if "esp32_test_overload" in l.get("log_text", "")
        ]
        self.assertTrue(len(crit_logs) >= 1, "Debe existir al menos una bitácora automática para el nodo desconectado")
        crit_log = crit_logs[0]

        self.assertIn(crit_log["predicted_severity"], SEVERITY_LEVELS)
        self.assertIn("desconectó automáticamente por sobrecarga", crit_log["log_text"])
        self.assertEqual(crit_log["action_taken"], get_recommended_action(crit_log["predicted_severity"]))

    def test_generate_periodic_endpoint(self):
        """Verifica la ruta HTTP POST /api/text-mining/generate-periodic para forzar bitácoras bajo demanda."""
        # Enviar telemetría previa
        self.client.post("/api/telemetry", json={"device_id": "esp32_endpoint_node", "current": 0.6, "relay_state": 1})

        res = self.client.post("/api/text-mining/generate-periodic", json={"window_minutes": 10})
        self.assertEqual(res.status_code, 200)
        data = res.get_json()

        self.assertEqual(data["status"], "success")
        self.assertIn("logs", data)
        self.assertTrue(data["count"] >= 1)

    def test_scheduler_lifecycle(self):
        """Verifica que start_scheduler y stop_scheduler no bloqueen la ejecución."""
        auto_log_service.start_scheduler(app=self.app, interval_minutes=10)
        self.assertTrue(auto_log_service._is_started)

        # Invocación repetida no debe duplicar schedulers
        auto_log_service.start_scheduler(app=self.app, interval_minutes=10)

        auto_log_service.stop_scheduler()
        self.assertFalse(auto_log_service._is_started)


if __name__ == "__main__":
    unittest.main()
