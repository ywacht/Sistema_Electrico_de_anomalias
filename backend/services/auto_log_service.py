"""
EcoGrid AI - Servicio de Generación Automática de Bitácoras e Incidentes
Asignatura: Minería de Texto (IA) & Sistemas Embebidos
Universidad Tecnológica de Calvillo (UTC)

Automatización de bitácoras operativas y técnicas para nodos ESP32:
1. Periódica (cada 10 min): evalúa telemetría reciente por cada nodo activo,
   redacta resumen de estado y clasifica severidad con NLP (Crítico / Moderado / Leve).
2. Por evento crítico: disparado al instante ante desconexión automática por
   sobrecarga, anomalía detectada o fuga de energía.

Persistencia unificada en MongoDB / SQLite a través de db_repo.
"""

import os
import time
import threading
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional

from backend.database import db_repo
from backend.services.ai_service import ai_service
from ai_engine.models.text_mining_classifier import get_recommended_action
from security.syslog_service import syslog_client, SyslogFacility, SyslogSeverity

try:
    from apscheduler.schedulers.background import BackgroundScheduler
    APSCHEDULER_AVAILABLE = True
except ImportError:
    APSCHEDULER_AVAILABLE = False


class AutoLogService:
    """
    Controlador central de generación y registro automatizado de bitácoras.
    """

    def __init__(self, cooldown_seconds: int = 30):
        self.cooldown_seconds = cooldown_seconds
        self._last_event_timestamps: Dict[tuple, float] = {}
        self._lock = threading.Lock()
        self._scheduler = None
        self._scheduler_thread = None
        self._stop_event = threading.Event()
        self._is_started = False

    def create_and_save_log(
        self,
        text: str,
        trigger: str = "auto",
        device_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Clasifica el texto utilizando el clasificador de minería de texto existente,
        obtiene la acción recomendada de la escala única (Crítico/Moderado/Leve)
        y lo almacena en la base de datos (MongoDB / SQLite).
        """
        clean_text = text.strip()
        analysis = ai_service.classify_maintenance_text(clean_text)

        predicted_severity = analysis.get("predicted_severity", "Leve")
        recommended_action = analysis.get("recommended_action") or get_recommended_action(predicted_severity)
        confidence = float(analysis.get("confidence", 0.95))

        # Almacenar en la misma tabla/colección que las bitácoras manuales
        log_entry = {
            "log_text": clean_text,
            "predicted_severity": predicted_severity,
            "confidence": confidence,
            "action_taken": recommended_action,
            "trigger": trigger,
            "device_id": device_id or "sistema",
        }
        saved_doc = db_repo.insert_incident_log(log_entry)

        # Si resulta clasificado como Crítico o requiere desconexión, disparar alerta Syslog
        if predicted_severity == "Crítico" or analysis.get("requires_shutdown"):
            syslog_client.send_log(
                facility=SyslogFacility.LOCAL2,
                severity=SyslogSeverity.CRITICAL,
                message=f"[AUTO_LOG] Bitácora Crítica ({trigger}) '{device_id or 'general'}': {clean_text[:90]}",
                msg_id="AUTO_BITACORA_CRIT",
            )

        return {
            "id": saved_doc.get("id") or saved_doc.get("_id"),
            "log_text": clean_text,
            "predicted_severity": predicted_severity,
            "confidence": confidence,
            "action_taken": recommended_action,
            "trigger": trigger,
            "device_id": device_id,
            "saved_doc": saved_doc,
        }

    def record_critical_event(
        self,
        device_id: str,
        event_type: str,
        current: float,
        reason: str = "",
        force: bool = False
    ) -> Optional[Dict[str, Any]]:
        """
        Disparador por evento crítico: genera de inmediato una bitácora describiendo
        el evento específico (desconexión, sobrecarga, fuga o anomalía).

        Incluye ventana de enfriamiento (cooldown) por par (device_id, event_type)
        para evitar saturar la base de datos si la telemetría continúa reportando la
        misma condición a alta frecuencia (ej. cada 2 segundos).
        """
        now = time.time()
        event_key = (device_id, event_type)

        with self._lock:
            last_time = self._last_event_timestamps.get(event_key, 0.0)
            if not force and (now - last_time < self.cooldown_seconds):
                return None  # Enfriamiento activo para este evento en este nodo
            self._last_event_timestamps[event_key] = now

        # Redacción del evento específico según el tipo
        if "desconexion" in event_type or "sobrecarga" in event_type:
            text = (
                f"Nodo {device_id} se desconectó automáticamente por sobrecarga de {current:.1f}A "
                f"({reason}). Protocolo de emergencia y aislamiento de carga ejecutado."
            )
        elif "fuga" in event_type:
            text = (
                f"Nodo {device_id}: detectada anomalía por fuga de energía o consumo parásito "
                f"({current:.1f}A). {reason}."
            )
        else:
            text = (
                f"Nodo {device_id}: evento anómalo crítico detectado ({current:.1f}A). "
                f"Causa: {reason}."
            )

        return self.create_and_save_log(text, trigger="evento_critico", device_id=device_id)

    def generate_periodic_logs(self, window_minutes: int = 10) -> List[Dict[str, Any]]:
        """
        Disparador periódico (cada 10 minutos):
        Consulta la telemetría reciente de cada nodo ESP32 activo, calcula promedio
        de corriente y conteo de incidentes, redacta el estado general, lo clasifica
        con minería de texto y lo persiste en la base de datos.
        """
        # Consultar historial reciente
        records = db_repo.query_timeseries(limit=600)
        now_epoch = time.time()
        window_seconds = window_minutes * 60
        cutoff_epoch = now_epoch - window_seconds

        # Agrupar registros por device_id
        device_samples: Dict[str, list] = {}
        for r in records:
            dev = (r.get("metadata") or {}).get("device_id")
            if not dev:
                continue

            epoch = r.get("epoch_time")
            # Si el registro está dentro de la ventana de tiempo (o si hay pocos registros totales en pruebas)
            if epoch is None or epoch >= cutoff_epoch or len(records) <= 30:
                device_samples.setdefault(dev, []).append(r)

        # Si no hubo telemetría en la ventana exacta pero hay dispositivos registrados en el sistema,
        # tomar los nodos conocidos con su última lectura
        if not device_samples:
            for r in records[-20:]:
                dev = (r.get("metadata") or {}).get("device_id")
                if dev:
                    device_samples.setdefault(dev, []).append(r)

        generated_logs = []

        for dev_id, samples in device_samples.items():
            if not samples:
                continue

            currents = [s["metrics"]["current"] for s in samples if "metrics" in s and "current" in s["metrics"]]
            avg_current = sum(currents) / len(currents) if currents else 0.0

            anomalies = [
                s for s in samples
                if (s.get("ai_evaluation") or {}).get("should_disconnect")
                or (s.get("ai_evaluation") or {}).get("pattern_class") in ["Sobrecarga / Anomalía", "Fuga / Consumo Parásito"]
            ]
            incidents_count = len(anomalies)

            # Redacción natural de bitácora periódica
            if incidents_count == 0:
                text = (
                    f"Nodo {dev_id}: operación normal, corriente promedio {avg_current:.1f}A, "
                    f"sin incidentes en los últimos {window_minutes} minutos."
                )
            else:
                text = (
                    f"Nodo {dev_id}: reporte de turno con {incidents_count} evento(s) anómalo(s) "
                    f"en los últimos {window_minutes} minutos, corriente promedio {avg_current:.1f}A."
                )

            entry = self.create_and_save_log(text, trigger="periodico", device_id=dev_id)
            generated_logs.append(entry)

        return generated_logs

    def start_scheduler(self, app=None, interval_minutes: int = 10):
        """
        Inicia el programador en segundo plano para generar bitácoras cada 10 minutos.
        Evita ejecuciones duplicadas con el recargador de Werkzeug/Flask.
        """
        with self._lock:
            if self._is_started:
                return

            # Si Werkzeug reloader está activo en desarrollo, solo el proceso hijo debe correr el scheduler
            if os.environ.get("WERKZEUG_RUN_MAIN") == "false":
                return

            self._is_started = True

        def scheduled_job():
            try:
                if app:
                    with app.app_context():
                        self.generate_periodic_logs(window_minutes=interval_minutes)
                else:
                    self.generate_periodic_logs(window_minutes=interval_minutes)
            except Exception as exc:
                print(f"[AUTO_LOG] Error durante ejecución periódica: {exc}")

        if APSCHEDULER_AVAILABLE:
            try:
                self._scheduler = BackgroundScheduler(daemon=True)
                self._scheduler.add_job(
                    func=scheduled_job,
                    trigger="interval",
                    minutes=interval_minutes,
                    id="ecogrid_periodic_bitacora",
                    replace_existing=True,
                )
                self._scheduler.start()
                print(f"[AUTO_LOG] Scheduler APScheduler iniciado (intervalo: {interval_minutes} min).")
                return
            except Exception as exc:
                print(f"[AUTO_LOG] No se pudo iniciar APScheduler ({exc}), recurriendo a Thread nativo.")

        # Fallback a hilo daemon estándar
        def _worker_loop():
            sleep_sec = interval_minutes * 60
            while not self._stop_event.is_set():
                self._stop_event.wait(sleep_sec)
                if not self._stop_event.is_set():
                    scheduled_job()

        self._scheduler_thread = threading.Thread(
            target=_worker_loop,
            daemon=True,
            name="AutoLogPeriodicSchedulerThread"
        )
        self._scheduler_thread.start()
        print(f"[AUTO_LOG] Scheduler de hilo daemon iniciado (intervalo: {interval_minutes} min).")

    def stop_scheduler(self):
        """Detiene el programador en segundo plano si está activo."""
        with self._lock:
            if not self._is_started:
                return
            self._is_started = False
            self._stop_event.set()

        if self._scheduler and self._scheduler.running:
            self._scheduler.shutdown(wait=False)
            self._scheduler = None


# Instancia singleton del servicio de bitácoras automáticas
auto_log_service = AutoLogService()
