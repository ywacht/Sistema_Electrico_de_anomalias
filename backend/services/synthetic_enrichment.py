"""
EcoGrid AI - Módulo de Enriquecimiento Sintético de Telemetría
Universidad Tecnológica de Calvillo (UTC)

NOTA DE ARQUITECTURA:
Este módulo es TEMPORAL. Se implementó debido a que el nodo ESP32 físico actual
solo cuenta con sensor de corriente (ACS712) y carece de transductores para voltaje
(ZMPT101B / PZEM-004T), factor de potencia, frecuencia, THD o temperatura.
Para que los clasificadores de IA (Redes Neuronales, KNN, SVM) continúen recibiendo
el vector completo de 8 variables físicas, este servicio sintetiza valores plausibles
físicamente coherentes con la corriente medida.

DEBE SER RETIRADO O DESACTIVADO CUANDO SE INCORPOREN SENSORES FÍSICOS COMPLETOS.
"""

import random


def enrich_telemetry(telemetry_data):
    """
    Rellena sintéticamente variables eléctricas ausentes basándose en la corriente
    y el estado del actuador/relé.
    """
    if not isinstance(telemetry_data, dict):
        return telemetry_data

    enriched = telemetry_data.copy()
    enriched_fields = []

    # Estado del relé
    relay_state = enriched.get("relay_state", 1)
    try:
        relay_state = int(relay_state)
    except (ValueError, TypeError):
        relay_state = 1

    # Corriente
    try:
        current = float(enriched.get("current", 0.0))
    except (ValueError, TypeError):
        current = 0.0

    # Si el relé está abierto (desconectado), la corriente hacia la carga es cero
    if relay_state == 0:
        current = 0.0
        enriched["current"] = 0.0

    # 1. Voltaje (V)
    if "voltage" not in enriched or enriched["voltage"] is None:
        enriched_fields.append("voltage")
        if relay_state == 0:
            # Línea abierta o nominal en barraje de entrada
            enriched["voltage"] = round(120.0 + random.uniform(-0.5, 0.5), 1)
        elif current >= 32.0:
            # Caída severa por sobrecarga
            drop = min(25.0, (current - 32.0) * 1.5 + 8.0)
            enriched["voltage"] = round(120.0 - drop + random.uniform(-1.0, 1.0), 1)
        elif current > 20.0:
            # Caída moderada por alta demanda
            enriched["voltage"] = round(117.0 + random.uniform(-1.5, 1.5), 1)
        else:
            # Nominal normal 118.0 - 122.5
            enriched["voltage"] = round(120.0 + random.uniform(-1.5, 1.5), 1)

    # 2. Factor de potencia (0.0 - 1.0)
    if "power_factor" not in enriched or enriched["power_factor"] is None:
        enriched_fields.append("power_factor")
        if current >= 32.0:
            enriched["power_factor"] = round(0.85 + random.uniform(-0.03, 0.03), 2)
        elif current > 20.0:
            enriched["power_factor"] = round(0.91 + random.uniform(-0.02, 0.02), 2)
        else:
            enriched["power_factor"] = round(0.95 + random.uniform(-0.02, 0.02), 2)

    # 3. Frecuencia (Hz)
    if "frequency" not in enriched or enriched["frequency"] is None:
        enriched_fields.append("frequency")
        enriched["frequency"] = round(60.0 + random.uniform(-0.15, 0.15), 1)

    # 4. THD - Distorsión Armónica Total (%)
    if "thd" not in enriched or enriched["thd"] is None:
        enriched_fields.append("thd")
        if current >= 32.0:
            # THD alto asociado a sobrecargas y conmutaciones bruscas (>15%)
            extra_thd = min(15.0, (current - 32.0) * 0.8)
            enriched["thd"] = round(16.0 + extra_thd + random.uniform(-0.5, 1.5), 1)
        elif current > 20.0:
            enriched["thd"] = round(7.0 + random.uniform(-0.5, 2.0), 1)
        else:
            # 2.0 - 5.0%
            enriched["thd"] = round(2.5 + (current / 10.0) + random.uniform(-0.3, 0.4), 1)

    # 5. Temperatura (°C)
    if "temperature" not in enriched or enriched["temperature"] is None:
        enriched_fields.append("temperature")
        if current >= 32.0:
            # Sobrecalentamiento crítico (>68°C)
            extra_t = min(30.0, (current - 32.0) * 1.5)
            enriched["temperature"] = round(70.0 + extra_t + random.uniform(-1.0, 2.0), 1)
        elif current > 20.0:
            enriched["temperature"] = round(45.0 + random.uniform(-2.0, 3.0), 1)
        else:
            # Rango 27.0 - 36.0°C
            enriched["temperature"] = round(28.0 + (current * 0.7) + random.uniform(-0.5, 1.0), 1)

    # Potencia activa (W) y reactiva (VAR) derivadas
    v = enriched["voltage"]
    i = enriched["current"]
    pf = enriched["power_factor"]

    if "active_power" not in enriched or enriched["active_power"] is None:
        enriched_fields.append("active_power")
        enriched["active_power"] = round(v * i * pf, 2)

    if "reactive_power" not in enriched or enriched["reactive_power"] is None:
        enriched_fields.append("reactive_power")
        sin_phi = (max(0.0, 1.0 - pf ** 2)) ** 0.5
        enriched["reactive_power"] = round(v * i * sin_phi, 2)

    if "power" not in enriched:
        enriched["power"] = enriched["active_power"]

    enriched["_synthetic_enrichment"] = True
    enriched["_enriched_fields"] = enriched_fields

    return enriched
