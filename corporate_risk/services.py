from __future__ import annotations
from dateutil.relativedelta import relativedelta
from dataclasses import dataclass
from statistics import mean, median
from typing import Any
import json
import logging
import math
import random

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import httpx

from .models import (
    MonteCarloKorporatConfig,
    MonteCarloKorporatHistory,
    MonteCarloKorporatResult,
    AIInsightKorporat,
    RiskMetric,
    MonteCarloMetricHistory,
    MonteCarloForecastAssumption,
    MultiMetricMonteCarloResult,
    MultiMetricAIInsightKorporat,
)
from .distribution_analysis import analyze_distribution_recommendation
from risk.models import AppSetting
import re

logger = logging.getLogger(__name__)

MONTH_NAMES_ID = {
    1: "Januari",
    2: "Februari",
    3: "Maret",
    4: "April",
    5: "Mei",
    6: "Juni",
    7: "Juli",
    8: "Agustus",
    9: "September",
    10: "Oktober",
    11: "November",
    12: "Desember",
}


def _format_month_year_id(value):
    if not value:
        return ""
    return f"{MONTH_NAMES_ID.get(value.month, value.strftime('%B'))} {value.year}"


def _percentile(values, q):
    if not values:
        return 0.0

    values = sorted(float(v) for v in values)
    if len(values) == 1:
        return values[0]

    k = (len(values) - 1) * q
    f = math.floor(k)
    c = math.ceil(k)

    if f == c:
        return values[int(k)]

    return values[f] * (c - k) + values[c] * (k - f)


def _safe_float(value):
    try:
        number = float(value or 0)
        if not math.isfinite(number):
            return 0.0
        return number
    except Exception:
        return 0.0


def _decimal(value, digits=4, max_digits=24):
    if value in (None, ""):
        return None
    number = _safe_float(value)
    if not math.isfinite(number):
        return None

    integer_digits = max(max_digits - digits, 1)
    quantizer = Decimal(1).scaleb(-digits)
    # SQLite stores large NUMERIC values as floats in some cases. A mathematical
    # max like 99999999999999.9999 can round up to 100000000000000 and break
    # Django's Decimal converter on read, so keep a small safety margin.
    max_abs = (Decimal(10) ** integer_digits) * Decimal("0.99")

    try:
        decimal_value = Decimal(str(number))
        if decimal_value > max_abs:
            decimal_value = max_abs
        elif decimal_value < -max_abs:
            decimal_value = -max_abs
        return decimal_value.quantize(quantizer, rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError, OverflowError):
        return None


def _decimal_18(value, digits=4):
    return _decimal(value, digits=digits, max_digits=18)


def _decimal_probability(value):
    return _decimal(value, digits=2, max_digits=6)


def _extract_json_object(text: str) -> dict[str, Any]:
    if not text:
        return {}
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.strip("`")
        if cleaned.lower().startswith("json"):
            cleaned = cleaned[4:].strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start >= 0 and end > start:
            return json.loads(cleaned[start:end + 1])
    return {}


def _gemini_generate_management_language(setting: AppSetting, prompt: str) -> dict[str, str]:
    model_name = setting.ai_model or "gemini-3.1-flash-lite"
    if model_name.startswith("gpt-"):
        model_name = "gemini-3.1-flash-lite"
    base_url = setting.ai_base_url or "https://generativelanguage.googleapis.com/v1beta"
    if "api.openai.com" in base_url:
        base_url = "https://generativelanguage.googleapis.com/v1beta"
    base_url = base_url.rstrip("/")
    if base_url == "https://generativelanguage.googleapis.com":
        base_url = f"{base_url}/v1beta"
    url = f"{base_url}/models/{model_name}:generateContent"
    response = httpx.post(
        url,
        headers={"x-goog-api-key": setting.runtime_ai_api_key},
        json={
            "contents": [
                {
                    "role": "user",
                    "parts": [{"text": prompt}],
                }
            ],
            "generationConfig": {
                "temperature": float(setting.ai_temperature or 0.2),
                "responseMimeType": "application/json",
            },
        },
        timeout=30,
    )
    response.raise_for_status()
    payload = response.json()
    candidates = payload.get("candidates") or []
    if not candidates:
        return {}
    parts = ((candidates[0].get("content") or {}).get("parts") or [])
    text = "\n".join(part.get("text", "") for part in parts).strip()
    return _extract_json_object(text)


def _openai_response_output_text(payload) -> str:
    # V4.11.12-r2 — extract text from raw OpenAI Responses API payload.
    if not isinstance(payload, dict):
        return ""

    direct = payload.get("output_text")
    if isinstance(direct, str) and direct.strip():
        return direct.strip()

    texts = []
    for item in payload.get("output") or []:
        if not isinstance(item, dict):
            continue
        for content in item.get("content") or []:
            if not isinstance(content, dict):
                continue
            text = content.get("text")
            if isinstance(text, str) and text.strip():
                texts.append(text.strip())

    return "\n".join(texts).strip()


def _openai_generate_management_language(setting: AppSetting, prompt: str) -> dict[str, str]:
    # V4.11.12-r2 — OpenAI Responses API adapter for Multi Metric AI Insight.
    model_name = (setting.ai_model or "gpt-5.6-sol").strip()
    if model_name.startswith("gemini"):
        model_name = "gpt-5.6-sol"

    base_url = (setting.ai_base_url or "https://api.openai.com/v1").rstrip("/")
    if "generativelanguage.googleapis.com" in base_url:
        base_url = "https://api.openai.com/v1"

    url = base_url if base_url.endswith("/responses") else f"{base_url}/responses"

    schema = {
        "type": "object",
        "properties": {
            "executive_summary": {"type": "string"},
            "key_findings": {"type": "string"},
            "recommended_actions": {"type": "string"},
        },
        "required": ["executive_summary", "key_findings", "recommended_actions"],
        "additionalProperties": False,
    }

    request_payload = {
        "model": model_name,
        "input": [
            {
                "role": "system",
                "content": (
                    "Anda adalah konsultan Enterprise Risk Management untuk Direksi PLN Batam. "
                    "Gunakan hanya fakta yang diberikan. Jangan mengubah angka Monte Carlo. "
                    "Keluarkan JSON sesuai schema."
                ),
            },
            {
                "role": "user",
                "content": prompt,
            },
        ],
        "max_output_tokens": 4096,
        "text": {
            "format": {
                "type": "json_schema",
                "name": "erm_multi_metric_ai_insight",
                "strict": True,
                "schema": schema,
            }
        },
        "temperature": float(setting.ai_temperature or 0.2),
    }

    headers = {
        "Authorization": f"Bearer {setting.runtime_ai_api_key}",
        "Content-Type": "application/json",
    }

    response = httpx.post(
        url,
        headers=headers,
        json=request_payload,
        timeout=60,
    )

    # Retry once without temperature if the selected model/config rejects it.
    if response.status_code == 400:
        response_text = (response.text or "").lower()
        if "temperature" in response_text and (
            "unsupported" in response_text
            or "not supported" in response_text
            or "invalid" in response_text
        ):
            request_payload.pop("temperature", None)
            response = httpx.post(
                url,
                headers=headers,
                json=request_payload,
                timeout=60,
            )

    response.raise_for_status()

    payload = response.json()
    text = _openai_response_output_text(payload)
    data = _extract_json_object(text)

    if not data:
        raise ValueError(
            "OpenAI Responses API tidak menghasilkan JSON AI Insight yang dapat diparsing."
        )

    logger.info(
        "OpenAI AI Insight SUCCESS provider=openai model=%s request_id=%s",
        model_name,
        response.headers.get("x-request-id", "-"),
    )
    return data


def _generate_management_language(setting: AppSetting, prompt: str) -> dict[str, str]:
    # V4.11.12-r2 — dispatch Multi Metric AI Insight to configured provider.
    provider = (setting.ai_provider or "").strip().lower()

    if provider == AppSetting.AI_PROVIDER_GEMINI:
        return _gemini_generate_management_language(setting, prompt)

    if provider == AppSetting.AI_PROVIDER_OPENAI:
        return _openai_generate_management_language(setting, prompt)

    raise ValueError(
        f"Provider AI '{provider or '-'}' belum didukung untuk Multi Metric AI Insight."
    )


def _coerce_ai_text(value, fallback: str) -> str:
    if isinstance(value, str):
        cleaned = value.strip()
        return cleaned or fallback
    if isinstance(value, list):
        cleaned = "\n".join(str(item).strip() for item in value if str(item).strip())
        return cleaned or fallback
    return fallback


def _polish_multi_metric_insight_with_ai(
    result,
    executive_summary: str,
    key_findings: str,
    recommended_actions: str,
) -> tuple[str, str, str]:
    setting = AppSetting.get_solo()
    if not setting.ai_aktif or not setting.runtime_ai_api_key:
        return executive_summary, key_findings, recommended_actions
    provider = (setting.ai_provider or "").strip().lower()
    if provider not in {
        AppSetting.AI_PROVIDER_GEMINI,
        AppSetting.AI_PROVIDER_OPENAI,
    }:
        return executive_summary, key_findings, recommended_actions

    prompt = f"""
Anda adalah konsultan Enterprise Risk Management untuk Direksi PLN Batam.

Tugas:
1. Tulis ulang insight menjadi memo manajemen untuk Direksi, bukan sekadar parafrase template.
2. Pertahankan semua angka penting dan konteks risiko. Jangan menambah fakta baru.
3. Gunakan Bahasa Indonesia.
4. Gunakan gaya yang tajam, natural, dan berorientasi keputusan.
5. Jangan memakai kalimat template seperti "prioritaskan mitigasi pada metric dengan kontribusi risiko terbesar" kecuali dibuat spesifik.
6. Kembalikan JSON valid saja dengan key:
   executive_summary, key_findings, recommended_actions.

Format isi:
- executive_summary: 1-2 paragraf pendek, diawali dengan implikasi manajemen utama.
- key_findings: 3-5 poin ringkas dalam baris terpisah; jelaskan sinyal risiko, driver, dan dampak terhadap target.
- recommended_actions: 3-5 aksi spesifik dalam format 30/60/90 hari atau trigger eskalasi, bukan daftar generik.

Konteks hasil simulasi:
- Risiko: {result.corporate_risk_item}
- Periode forecast: {result.forecast_periode}
- Status target: {result.target_status or "-"}
- Status risiko: {result.risk_status or "-"}
- Composite score: {result.composite_score}
- P80 score: {result.p80_score}

Teks awal:
{{
  "executive_summary": {json.dumps(executive_summary, ensure_ascii=False)},
  "key_findings": {json.dumps(key_findings, ensure_ascii=False)},
  "recommended_actions": {json.dumps(recommended_actions, ensure_ascii=False)}
}}
"""

    try:
        data = _generate_management_language(setting, prompt)
    except Exception as exc:
        logger.exception("External AI polish failed provider=%s model=%s result=%s: %s", provider, setting.ai_model, result.pk, exc)
        return executive_summary, key_findings, recommended_actions

    if not data:
        logger.warning("External AI polish returned empty response provider=%s model=%s result=%s", provider, setting.ai_model, result.pk)
        return executive_summary, key_findings, recommended_actions

    return (
        _coerce_ai_text(data.get("executive_summary"), executive_summary),
        _coerce_ai_text(data.get("key_findings"), key_findings),
        _coerce_ai_text(data.get("recommended_actions"), recommended_actions),
    )


def _replace_result(model, lookup, defaults):
    existing_pk = (
        model.objects
        .filter(**lookup)
        .values_list("pk", flat=True)
        .first()
    )

    if existing_pk:
        model.objects.filter(pk=existing_pk).update(**defaults)
        return model.objects.get(pk=existing_pk)

    return model.objects.create(**lookup, **defaults)


def _growth_rates(values):
    rates = []

    for i in range(1, len(values)):
        prev_value = _safe_float(values[i - 1])
        current_value = _safe_float(values[i])

        if prev_value <= 0:
            continue

        rate = (current_value - prev_value) / prev_value

        if math.isfinite(rate):
            rates.append(rate)

    return rates


def _stdev(values):
    if len(values) < 2:
        return 0.0
    avg = mean(values)
    return math.sqrt(mean([(value - avg) ** 2 for value in values]))


def _skewness(values):
    if len(values) < 3:
        return 0.0
    avg = mean(values)
    std = _stdev(values)
    if std <= 0:
        return 0.0
    return mean([((value - avg) / std) ** 3 for value in values])


def _distribution_label(distribution_type):
    labels = dict(MonteCarloKorporatConfig.DISTRIBUTION_CHOICES)
    return labels.get(distribution_type, distribution_type)


def _distribution_reason(distribution_type, values, rates):
    if distribution_type == "normal":
        return "Pola growth relatif simetris dan tidak terlihat sangat condong."
    if distribution_type == "lognormal":
        return "Data bernilai positif dan growth condong ke kanan, cocok untuk variabel yang tidak boleh negatif."
    if distribution_type == "triangular":
        return "Data histori terbatas, tetapi nilai minimum, paling mungkin, dan maksimum masih dapat dibaca."
    if distribution_type == "uniform":
        return "Sebaran histori relatif datar atau ketidakpastian dianggap sama di rentang minimum-maksimum."
    if distribution_type == "beta":
        return "Data terlihat berada dalam rentang terbatas sehingga cocok dimodelkan sebagai proporsi/range bounded."
    if distribution_type == "gamma":
        return "Data positif dan condong ke kanan, cocok untuk nilai dengan ekor kanan."
    if distribution_type == "weibull":
        return "Data positif dan cocok untuk pola risiko/waktu kejadian dengan ekor kanan."
    if distribution_type == "empirical":
        return "Histori masih terbatas atau pola tidak stabil, sehingga sampling langsung dari data historis lebih aman."
    return "Distribusi kandidat untuk simulasi."


def recommend_monte_carlo_distribution(values):
    values = [_safe_float(value) for value in values if value not in (None, "")]
    rates = _growth_rates(values)
    sample = rates if len(rates) >= 2 else values
    sample = [value for value in sample if math.isfinite(value)]

    if len(sample) < 3:
        recommended = "empirical"
    else:
        skew = _skewness(sample)
        min_value = min(sample)
        max_value = max(sample)
        avg_value = mean(sample)
        std_value = _stdev(sample)
        value_skew = _skewness(values) if len(values) >= 3 else 0
        bounded_range = max_value - min_value
        cv = abs(std_value / avg_value) if avg_value else 0
        all_positive_values = all(value > 0 for value in values)

        if len(sample) < 5:
            recommended = "triangular"
        elif all_positive_values and (skew > 1.0 or value_skew > 1.0):
            recommended = "lognormal"
        elif min_value >= 0 and max_value <= 1:
            recommended = "beta"
        elif all_positive_values and (skew > 0.6 or value_skew > 0.6) and cv > 0.5:
            recommended = "gamma"
        elif abs(skew) <= 0.5:
            recommended = "normal"
        elif bounded_range > 0 and std_value / bounded_range < 0.18:
            recommended = "uniform"
        elif all_positive_values and skew > 0.3:
            recommended = "weibull"
        else:
            recommended = "empirical"

    analysis = analyze_distribution_recommendation(None, values, recommended)
    candidates = []
    for value, label in MonteCarloKorporatConfig.DISTRIBUTION_CHOICES:
        candidate_analysis = analyze_distribution_recommendation(None, values, value)
        candidates.append({
            "value": value,
            "label": label,
            "recommended": value == recommended,
            "reason": candidate_analysis.get("reason_summary") or _distribution_reason(value, values, rates),
            "limitation": candidate_analysis.get("limitations", ""),
        })

    return {
        "recommended": recommended,
        "recommended_label": _distribution_label(recommended),
        "history_count": len(values),
        "growth_count": len(rates),
        "growth_mean": mean(rates) if rates else None,
        "growth_std": _stdev(rates) if rates else None,
        "growth_min": min(rates) if rates else None,
        "growth_max": max(rates) if rates else None,
        "growth_median": median(rates) if rates else None,
        "growth_skewness": _skewness(rates) if len(rates) >= 3 else None,
        "candidates": candidates,
        "reason_summary": analysis["reason_summary"],
        "reason_detail": analysis["reason_detail"],
        "limitations": analysis["limitations"],
        "confidence": analysis["confidence"],
        "data_quality_warnings": analysis["data_quality_warnings"],
        "alternative_distributions": analysis["alternative_distributions"],
        "analysis": analysis,
    }


def _sample_beta_from_rates(rates):
    min_rate = min(rates)
    max_rate = max(rates)
    if max_rate <= min_rate:
        return rates[0]
    normalized = [(rate - min_rate) / (max_rate - min_rate) for rate in rates]
    avg = mean(normalized)
    variance = mean([(value - avg) ** 2 for value in normalized])
    if variance <= 0 or avg <= 0 or avg >= 1:
        sample = random.betavariate(2, 2)
    else:
        common = (avg * (1 - avg) / variance) - 1
        alpha = max(avg * common, 0.5)
        beta = max((1 - avg) * common, 0.5)
        sample = random.betavariate(alpha, beta)
    return min_rate + sample * (max_rate - min_rate)


def _sample_growth(rates, avg_growth, std_growth, distribution_type):
    if distribution_type == "empirical":
        return random.choice(rates)

    if distribution_type == "triangular":
        return random.triangular(min(rates), max(rates), avg_growth)

    if distribution_type == "uniform":
        return random.uniform(min(rates), max(rates))

    if distribution_type == "lognormal":
        gross_rates = [max(1 + rate, 0.0001) for rate in rates]
        logs = [math.log(value) for value in gross_rates]
        return random.lognormvariate(mean(logs), _stdev(logs)) - 1

    if distribution_type == "beta":
        return _sample_beta_from_rates(rates)

    if distribution_type == "gamma":
        shift = abs(min(rates)) + 0.0001 if min(rates) <= 0 else 0
        shifted = [rate + shift for rate in rates]
        avg = mean(shifted)
        variance = _stdev(shifted) ** 2
        if avg <= 0 or variance <= 0:
            return avg_growth
        shape = max((avg ** 2) / variance, 0.1)
        scale = max(variance / avg, 0.0001)
        return random.gammavariate(shape, scale) - shift

    if distribution_type == "weibull":
        shift = abs(min(rates)) + 0.0001 if min(rates) <= 0 else 0
        shifted = [rate + shift for rate in rates]
        avg = mean(shifted)
        if avg <= 0:
            return avg_growth
        shape = 1.5
        scale = avg / math.gamma(1 + (1 / shape))
        return random.weibullvariate(scale, shape) - shift

    return random.gauss(avg_growth, std_growth)


# COP_END_OF_PERIOD_V1
def _is_cop_position_metric(metric):
    name = " ".join(str(getattr(metric, "name", "")).casefold().replace("_", " ").replace("-", " ").split())
    unit = str(getattr(metric, "unit", "")).strip().casefold()
    return unit in {"hari", "day", "days"} and ("cop" in name.split() or "collection period" in name)


def _cop_forecast_horizon(metric, histories, forecast_periode, fallback):
    if not _is_cop_position_metric(metric):
        return fallback
    cutoff = forecast_periode.tanggal_selesai
    last = histories[-1].tanggal_data
    if cutoff is None or last is None or (last.year, last.month) != (cutoff.year, cutoff.month):
        raise ValueError("COP membutuhkan data aktual untuk bulan periode simulasi.")
    dates = [(h.tanggal_data.year, h.tanggal_data.month) for h in histories]
    if len(dates) != len(set(dates)):
        raise ValueError("Histori COP memiliki lebih dari satu observasi dalam satu bulan.")
    return 12 - cutoff.month


def _simulate_metric(
    values,
    months_ahead=9,
    n_simulations=10000,
    actual_total=None,
    distribution_type="normal",
    sma_window: int | None = None,
    end_of_period=False,
    rng_seed=None,
    capture_monthly_draws=False,
):
    """
    V4.12 — Rolling SMA monthly forecast for internal/history_sma models.

    Method:
    - P50 bulan pertama = SMA histori terakhir.
    - P50 bulan berikutnya = rolling/recursive SMA yang memasukkan P50 bulan
      forecast sebelumnya ke dalam window.
    - Ketidakpastian bulanan tetap menggunakan sigma histori yang sama agar
      perubahan V4.12 berfokus pada baseline bulanan, bukan mengganti kalibrasi
      volatilitas model.
    - P5/P50/P95 tahunan tetap dihitung dari distribusi TOTAL simulation_totals.
    - Imported assumptions / Crystal Ball memakai simulator terpisah dan tidak
      melewati fungsi ini.
    """
    # COP selects the closing month; SUM behavior is preserved verbatim.
    if end_of_period:
        if str(distribution_type).casefold() != "normal":
            raise ValueError("COP posisi saat ini mendukung Normal. Pilih Normal secara eksplisit.")
        if int(months_ahead) != months_ahead or not 0 <= int(months_ahead) <= 12:
            raise ValueError("Horizon COP tidak valid.")
        if int(n_simulations) < 1000:
            raise ValueError("COP memerlukan minimal 1000 trials.")
        raw_values = [float(v) for v in values]
        if any(not math.isfinite(v) or v < 0 for v in raw_values):
            raise ValueError("Histori COP harus finite dan tidak negatif.")
    rng = random.Random(rng_seed) if end_of_period or capture_monthly_draws else random

    if len(values) < 3:
        raise ValueError("Data histori metric belum cukup. Minimal 3 periode.")

    values = [_safe_float(v) for v in values]
    values = [v for v in values if math.isfinite(v)]

    if not values:
        raise ValueError("Data histori metric kosong/invalid.")

    window = int(sma_window or min(len(values), 3))
    window = max(1, min(window, len(values)))

    # Existing uncertainty calibration is retained.
    initial_p50 = mean(values[-window:])
    historical_p15 = _percentile(values, 0.15)
    std_dev = initial_p50 - historical_p15
    sigma = max(abs(std_dev), 0.0001)

    actual_total = (
        _safe_float(actual_total)
        if actual_total is not None
        else sum(values)
    )

    if end_of_period:
        actual_total = values[-1]

    # ------------------------------------------------------------------
    # V4.12 — deterministic recursive monthly P50 baseline.
    #
    # Example SMA-3:
    # Sep = mean(Jun, Jul, Aug)
    # Oct = mean(Jul, Aug, Sep_P50)
    # Nov = mean(Aug, Sep_P50, Oct_P50)
    # Dec = mean(Sep_P50, Oct_P50, Nov_P50)
    # ------------------------------------------------------------------
    rolling_values = list(values)
    rolling_p50 = []

    for _month_idx in range(int(months_ahead)):
        month_p50 = mean(rolling_values[-window:])
        rolling_p50.append(month_p50)
        rolling_values.append(month_p50)

    # Monte Carlo annual totals use the SAME month-specific baseline path.
    simulation_totals: list[float] = []
    monthly_draws_for_raf = [[] for _ in rolling_p50] if capture_monthly_draws else None

    for _ in range(int(n_simulations)):
        total = float(actual_total)

        for month_index, month_p50 in enumerate(rolling_p50):
            sampled = rng.gauss(month_p50, sigma)
            sampled = max(sampled, 0.0)
            if capture_monthly_draws:
                monthly_draws_for_raf[month_index].append(sampled)
            total = sampled if end_of_period else total + sampled

        simulation_totals.append(total)

    # Percentile total dari distribusi total, bukan penjumlahan percentile bulanan.
    p5_total = _percentile(simulation_totals, 0.05)
    p20_total = _percentile(simulation_totals, 0.20)
    p40_total = _percentile(simulation_totals, 0.40)
    p50_total = _percentile(simulation_totals, 0.50)
    p60_total = _percentile(simulation_totals, 0.60)
    p80_total = _percentile(simulation_totals, 0.80)
    p90_total = _percentile(simulation_totals, 0.90)
    p95_total = _percentile(simulation_totals, 0.95)

    if end_of_period:
        future_mean_total = rolling_p50[-1] if rolling_p50 else float(actual_total)
        full_year_expected = future_mean_total
    else:
        future_mean_total = sum(rolling_p50)
        full_year_expected = float(actual_total) + future_mean_total

    # Projection rows UI now expose a distinct P50 for every forecast month.
    projection_rows = []

    for idx, month_p50 in enumerate(rolling_p50, start=1):
        month_p15 = max(month_p50 - sigma, 0.0)

        monthly_draws = [
            max(rng.gauss(month_p50, sigma), 0.0)
            for _ in range(2000)
        ]

        projection_rows.append({
            "bulan_index": idx,
            "mean": month_p50,
            "p15": month_p15,
            "p50": month_p50,
            "p20": _percentile(monthly_draws, 0.20),
            "p40": _percentile(monthly_draws, 0.40),
            "p60": _percentile(monthly_draws, 0.60),
            "p80": _percentile(monthly_draws, 0.80),
            "stdev_f": sigma,
            "source": "history_rolling_sma",
        })

    return {
        "actual_total": float(actual_total),
        "future_mean_total": float(future_mean_total),
        "full_year_expected": float(full_year_expected),
        "p5_total": float(p5_total),
        "p20_total": float(p20_total),
        "p40_total": float(p40_total),
        "p50_total": float(p50_total),
        "p60_total": float(p60_total),
        "p80_total": float(p80_total),
        "p90_total": float(p90_total),
        "p95_total": float(p95_total),
        "min_total": float(
            min(simulation_totals) if simulation_totals else 0.0
        ),
        "max_total": float(
            max(simulation_totals) if simulation_totals else 0.0
        ),
        "distribution_type": distribution_type,
        "distribution_label": _distribution_label(distribution_type),
        "projection_rows": projection_rows,
        **({"raf_monthly_draws": monthly_draws_for_raf} if capture_monthly_draws else {}),
        "simulation_totals": simulation_totals,
        "descriptive_stats": {
            "mean": float(mean(values)),
            "std": float(_stdev(values)),
            "min": float(min(values)),
            "max": float(max(values)),
            "skewness": float(_skewness(values)),
            "sma_window": window,
            "f_p50": float(initial_p50),
            "f_p15": float(historical_p15),
            "std_dev": float(std_dev),
            "forecast_method": "rolling_sma_recursive_baseline",
            "rolling_p50": [float(value) for value in rolling_p50],
            **({
                "aggregation_method": "end_of_period",
                "rng_seed": rng_seed,
                "actual_semantics": "latest_observed_position",
                "forecast_semantics": "December_position",
                "uncertainty_method": "legacy_history_p15_sigma_normal_zero_floor",
                "patch": "COP_END_OF_PERIOD_V1",
            } if end_of_period else {}),
        },
    }


def _imported_dependency_config(assumptions):
    """Return a normalized dependency configuration stored in assumption metadata.

    The configuration is deliberately metadata-based so validated external models can
    express dependency without a schema migration.  V4.3 currently supports an
    equicorrelated Normal factor model for SUM metrics.
    """
    if not assumptions:
        return {}
    metadata = getattr(assumptions[0], "source_metadata", None) or {}
    config = metadata.get("dependency_model") or {}
    if not isinstance(config, dict):
        return {}
    return config


def _equicorrelated_normal_draws(*, normalized, rng, rho):
    count = len(normalized)
    if count <= 1:
        return [rng.gauss(mean_value, sigma) for _a, mean_value, sigma in normalized]
    min_rho = -1.0 / (count - 1)
    rho = max(min(float(rho), 0.999999), min_rho + 1e-9)
    if rho < 0:
        # Negative equicorrelation needs a matrix factorization.  V4.3 intentionally
        # rejects it rather than silently using the wrong covariance structure.
        raise ValueError("Equicorrelation negatif belum didukung oleh imported assumptions V4.3.")
    common = rng.gauss(0.0, 1.0)
    common_scale = math.sqrt(rho)
    idio_scale = math.sqrt(1.0 - rho)
    return [
        mean_value + sigma * (common_scale * common + idio_scale * rng.gauss(0.0, 1.0))
        for _a, mean_value, sigma in normalized
    ]


def _simulate_metric_from_imported_assumptions(
    *,
    actual_total,
    assumptions,
    n_simulations=10000,
    rng_seed=None,
):
    """Simulate annual SUM metric from explicit month-by-month imported assumptions.

    V1 intentionally supports Normal assumptions only because the validated Crystal Ball
    workbook uses Normal(mean, stddev) for Sep-Dec 2026. This keeps the imported mode
    auditable and prevents silently applying the legacy SMA model.
    """
    if not assumptions:
        raise ValueError("Imported forecast assumptions tidak tersedia.")

    normalized = []
    for assumption in assumptions:
        distribution = (assumption.distribution_type or "normal").lower()
        if distribution != "normal":
            raise ValueError(
                f"Imported assumption V1 hanya mendukung distribusi Normal; "
                f"ditemukan '{distribution}' pada {assumption.forecast_date}."
            )
        mean_value = _safe_float(assumption.mean_value)
        sigma = abs(_safe_float(assumption.stddev_value))
        normalized.append((assumption, mean_value, max(sigma, 0.0001)))

    dependency = _imported_dependency_config(assumptions)
    dependency_type = str(dependency.get("type") or "independent").lower()
    truncate_at_zero = bool(dependency.get("truncate_at_zero", True))
    rho = _safe_float(dependency.get("rho")) if dependency_type == "equicorrelation" else 0.0

    rng = random.Random(rng_seed)
    actual_total = _safe_float(actual_total)
    simulation_totals = []
    for _ in range(int(n_simulations)):
        total = actual_total
        if dependency_type == "equicorrelation":
            draws = _equicorrelated_normal_draws(normalized=normalized, rng=rng, rho=rho)
        elif dependency_type in ("", "independent", "none"):
            draws = [rng.gauss(mean_value, sigma) for _a, mean_value, sigma in normalized]
        else:
            raise ValueError(f"Dependency model imported assumptions belum didukung: {dependency_type}")
        for sampled in draws:
            total += max(sampled, 0.0) if truncate_at_zero else sampled
        simulation_totals.append(total)

    projection_rows = []
    for idx, (assumption, mean_value, sigma) in enumerate(normalized, start=1):
        p15 = _safe_float(assumption.p15_value) if assumption.p15_value is not None else mean_value - sigma
        projection_rows.append({
            "bulan_index": idx,
            "forecast_date": assumption.forecast_date.isoformat(),
            "mean": mean_value,
            "p15": p15,
            "p50": mean_value,
            "p20": mean_value - 0.8416212335729143 * sigma,
            "p40": mean_value - 0.2533471031357997 * sigma,
            "p60": mean_value + 0.2533471031357997 * sigma,
            "p80": mean_value + 0.8416212335729143 * sigma,
            "stdev_f": sigma,
            "source": "imported_assumption",
        })

    future_mean_total = sum(mean_value for _a, mean_value, _s in normalized)
    return {
        "actual_total": actual_total,
        "future_mean_total": future_mean_total,
        "full_year_expected": actual_total + future_mean_total,
        "p5_total": _percentile(simulation_totals, 0.05),
        "p20_total": _percentile(simulation_totals, 0.20),
        "p40_total": _percentile(simulation_totals, 0.40),
        "p50_total": _percentile(simulation_totals, 0.50),
        "p60_total": _percentile(simulation_totals, 0.60),
        "p80_total": _percentile(simulation_totals, 0.80),
        "p90_total": _percentile(simulation_totals, 0.90),
        "p95_total": _percentile(simulation_totals, 0.95),
        "min_total": min(simulation_totals),
        "max_total": max(simulation_totals),
        "distribution_type": "normal",
        "distribution_label": _distribution_label("normal"),
        "projection_rows": projection_rows,
        "simulation_totals": simulation_totals,
        "descriptive_stats": {
            "source": "imported_assumptions",
            "assumption_count": len(normalized),
            "rng_seed": rng_seed,
            "dependency_type": dependency_type,
            "correlation_rho": rho if dependency_type == "equicorrelation" else None,
            "truncate_at_zero": truncate_at_zero,
        },
    }


def _simulate_rate_from_imported_assumptions(
    *,
    actual_values,
    assumptions,
    n_simulations=10000,
    rng_seed=None,
):
    """Simulate a full-year RATE as the arithmetic mean of monthly rates.

    This is intentionally distinct from SUM and RATIO semantics.  It matches the
    validated Risk #10 gas-price workbook, whose annual figure is
    ``AVERAGE(monthly_rate_Jan:Dec)``.  Monthly Normal draws are *not* truncated
    at zero so the stochastic model remains analytically equivalent to the
    imported Normal assumptions.
    """
    if not assumptions:
        raise ValueError("Imported forecast assumptions tidak tersedia.")

    actual_values = [_safe_float(value) for value in (actual_values or [])]
    if not actual_values:
        raise ValueError("RATE membutuhkan actual period values sebelum forecast.")

    normalized = []
    for assumption in assumptions:
        distribution = (assumption.distribution_type or "normal").lower()
        if distribution != "normal":
            raise ValueError(
                f"Imported assumption RATE V1 hanya mendukung distribusi Normal; "
                f"ditemukan '{distribution}' pada {assumption.forecast_date}."
            )
        mean_value = _safe_float(assumption.mean_value)
        sigma = abs(_safe_float(assumption.stddev_value))
        normalized.append((assumption, mean_value, max(sigma, 0.0000001)))

    actual_sum = sum(actual_values)
    actual_count = len(actual_values)
    future_count = len(normalized)
    total_periods = actual_count + future_count
    rng = random.Random(rng_seed)
    simulation_totals = []
    for _ in range(int(n_simulations)):
        total_rate = actual_sum
        for _assumption, mean_value, sigma in normalized:
            total_rate += rng.gauss(mean_value, sigma)
        simulation_totals.append(total_rate / total_periods)

    projection_rows = []
    for idx, (assumption, mean_value, sigma) in enumerate(normalized, start=1):
        p15 = _safe_float(assumption.p15_value) if assumption.p15_value is not None else mean_value - sigma
        projection_rows.append({
            "bulan_index": idx,
            "forecast_date": assumption.forecast_date.isoformat(),
            "mean": mean_value,
            "p15": p15,
            "p50": mean_value,
            "p20": mean_value - 0.8416212335729143 * sigma,
            "p40": mean_value - 0.2533471031357997 * sigma,
            "p60": mean_value + 0.2533471031357997 * sigma,
            "p80": mean_value + 0.8416212335729143 * sigma,
            "stdev_f": sigma,
            "source": "imported_assumption_rate",
        })

    annual_expected = (actual_sum + sum(mean_value for _a, mean_value, _s in normalized)) / total_periods
    future_mean = sum(mean_value for _a, mean_value, _s in normalized) / future_count
    actual_mean = actual_sum / actual_count
    return {
        "actual_total": actual_mean,
        "future_mean_total": future_mean,
        "full_year_expected": annual_expected,
        "p5_total": _percentile(simulation_totals, 0.05),
        "p20_total": _percentile(simulation_totals, 0.20),
        "p40_total": _percentile(simulation_totals, 0.40),
        "p50_total": _percentile(simulation_totals, 0.50),
        "p60_total": _percentile(simulation_totals, 0.60),
        "p80_total": _percentile(simulation_totals, 0.80),
        "p90_total": _percentile(simulation_totals, 0.90),
        "p95_total": _percentile(simulation_totals, 0.95),
        "min_total": min(simulation_totals),
        "max_total": max(simulation_totals),
        "distribution_type": "normal",
        "distribution_label": _distribution_label("normal"),
        "projection_rows": projection_rows,
        "simulation_totals": simulation_totals,
        "descriptive_stats": {
            "source": "imported_assumptions_rate",
            "aggregation_method": "arithmetic_mean_monthly",
            "assumption_count": future_count,
            "actual_count": actual_count,
            "actual_sum": actual_sum,
            "actual_mean": actual_mean,
            "rng_seed": rng_seed,
        },
    }


def _latest_target_from_histories(histories):
    for history in reversed(histories):
        if history.target_value not in (None, ""):
            return _safe_float(history.target_value)
    return None


def _build_target_analysis(
    simulation_totals,
    target_value,
    actual_total=None,
    average_selling_price=0,
    risk_appetite_threshold=20,
    risk_appetite_value=None,
    direction=RiskMetric.DIRECTION_DECREASE,
):
    """Build target/risk analysis using the metric risk direction.

    ``decrease`` means a value below target is adverse, therefore P5 is the
    worst case. ``increase`` means a value above target is adverse, therefore
    P95 is the worst case.  The legacy default remains ``decrease`` so callers
    outside multi-metric Monte Carlo keep their historical semantics unless
    they explicitly pass a direction.
    """
    if not simulation_totals or target_value in (None, ""):
        return {}

    totals = [float(value) for value in simulation_totals]
    total_simulation = len(totals)
    target = _safe_float(target_value)
    selling_price = _safe_float(average_selling_price)
    threshold = _safe_float(risk_appetite_threshold)
    appetite_value = None if risk_appetite_value in (None, "") else _safe_float(risk_appetite_value)
    is_increase_risk = direction == RiskMetric.DIRECTION_INCREASE

    if is_increase_risk:
        achieved_count = sum(1 for value in totals if value <= target)
    else:
        achieved_count = sum(1 for value in totals if value >= target)
    not_achieved_count = len(totals) - achieved_count
    probability_achieve = achieved_count / len(totals) * 100
    probability_not_achieve = not_achieved_count / len(totals) * 100

    p5 = _percentile(totals, 0.05)
    baseline = _percentile(totals, 0.50)
    p95 = _percentile(totals, 0.95)
    worst_case = p95 if is_increase_risk else p5
    best_case = p5 if is_increase_risk else p95
    worst_case_percentile = "P95" if is_increase_risk else "P5"
    best_case_percentile = "P5" if is_increase_risk else "P95"
    forecast_total = baseline

    if is_increase_risk:
        target_gap = max(forecast_total - target, 0)
        var_95 = max(worst_case - target, 0)
        target_ok = forecast_total <= target
    else:
        target_gap = max(target - forecast_total, 0)
        var_95 = max(target - worst_case, 0)
        target_ok = forecast_total >= target

    potential_loss = target_gap * selling_price
    target_status = "Tercapai" if target_ok else "Tidak Tercapai"
    risk_status = "Aman" if target_ok else "Berisiko"
    requires_mitigation = probability_not_achieve >= threshold
    if appetite_value is not None and potential_loss > appetite_value:
        requires_mitigation = True

    recommendation = (
        "Perlu mitigasi: probabilitas tidak tercapai atau potential loss melewati risk appetite."
        if requires_mitigation
        else "Belum perlu mitigasi tambahan: tetap monitor realisasi dan driver utama."
    )

    return {
        "forecast_total": forecast_total,
        "actual_total": _safe_float(actual_total),
        "target_value": target,
        "target_gap": target_gap,
        "average_selling_price": selling_price,
        "potential_loss": potential_loss,
        "probability_achieve_target": probability_achieve,
        "probability_not_achieve_target": probability_not_achieve,
        "target_status": target_status,
        "risk_status": risk_status,
        "worst_case_value": worst_case,
        "worst_case_percentile": worst_case_percentile,
        "baseline_value": baseline,
        "best_case_value": best_case,
        "best_case_percentile": best_case_percentile,
        "p5_value": p5,
        "p95_value": p95,
        "var_95": var_95,
        "requires_mitigation": requires_mitigation,
        "risk_appetite_threshold": threshold,
        "risk_appetite_value": appetite_value,
        "achieved_count": achieved_count,
        "not_achieved_count": not_achieved_count,
        "total_simulation": total_simulation,
        "recommendation": recommendation,
        "distribution_sample": totals,
    }


def _normalize_metric_score(metric, projected_value, last_actual_value):
    """
    Normalisasi score ke skala 0-100 berbasis threshold.
    - increase: makin besar nilai dibanding threshold = makin berisiko
    - decrease: makin kecil nilai dibanding threshold = makin berisiko
    """

    projected_value = _safe_float(projected_value)
    threshold = _safe_float(getattr(metric, "threshold", 0))

    if threshold <= 0:
        return 0.0

    if metric.direction == "increase":
        score = (projected_value / threshold) * 100
    else:
        score = (threshold / projected_value) * 100 if projected_value > 0 else 100

    return max(0.0, min(score, 100.0))


def _status_from_score(score):
    score = _safe_float(score)

    if score <= 20:
        return "Rendah"
    if score <= 40:
        return "Moderat"
    if score <= 60:
        return "Tinggi"
    if score <= 80:
        return "Sangat Tinggi"

    return "Ekstrem"

def _build_multi_metric_projection_rows(metric_results):
    """
    Membentuk proyeksi bulanan agregat untuk Multi Metric Monte Carlo.
    Output berupa composite score bulanan berbasis bobot metric.
    """

    if not metric_results:
        return []

    total_months = len(metric_results[0].get("projection_rows", []))
    rows = []

    for idx in range(total_months):
        mean_score_total = 0.0
        p20_score_total = 0.0
        p40_score_total = 0.0
        p60_score_total = 0.0
        p80_score_total = 0.0

        contributions = []

        for metric_row in metric_results:
            projection_rows = metric_row.get("projection_rows", [])

            if idx >= len(projection_rows):
                continue

            projection = projection_rows[idx]
            weight_ratio = _safe_float(metric_row.get("weight_ratio"))

            mean_score = _safe_float(projection.get("mean_score"))
            p20_score = _safe_float(projection.get("p20_score"))
            p40_score = _safe_float(projection.get("p40_score"))
            p60_score = _safe_float(projection.get("p60_score"))
            p80_score = _safe_float(projection.get("p80_score"))

            mean_score_total += mean_score * weight_ratio
            p20_score_total += p20_score * weight_ratio
            p40_score_total += p40_score * weight_ratio
            p60_score_total += p60_score * weight_ratio
            p80_score_total += p80_score * weight_ratio

            contributions.append({
                "metric_name": metric_row.get("metric_name"),
                "contribution": p80_score * weight_ratio,
            })

        dominant_metric = "-"
        if contributions:
            dominant_metric = max(
                contributions,
                key=lambda x: _safe_float(x.get("contribution"))
            ).get("metric_name") or "-"

        rows.append({
            "bulan_index": idx + 1,
            "mean_score": round(mean_score_total, 4),
            "p20_score": round(p20_score_total, 4),
            "p40_score": round(p40_score_total, 4),
            "p60_score": round(p60_score_total, 4),
            "p80_score": round(p80_score_total, 4),
            "dominant_metric": dominant_metric,
        })

    return rows

def _build_multi_metric_history_rows(metric_results):
    if not metric_results:
        return []

    # Bug 4: gabungkan by tanggal (bukan index)
    all_dates = sorted(set(
        h.get("tanggal")
        for mr in metric_results
        for h in (mr.get("history_rows") or [])
        if h.get("tanggal")
    ))

    rows = []
    for tanggal in all_dates:
        actual_score_total = 0.0
        periode_label = "-"
        metric_values = []

        for metric_row in metric_results:
            history_rows = metric_row.get("history_rows", []) or []
            matching = next(
                (h for h in history_rows if h.get("tanggal") == tanggal),
                None
            )
            if not matching:
                continue

            weight_ratio = _safe_float(metric_row.get("weight_ratio"))
            actual_score = _safe_float(matching.get("actual_score"))
            actual_score_total += actual_score * weight_ratio
            periode_label = matching.get("periode") or periode_label

            metric_values.append({
                "metric_name": metric_row.get("metric_name") or "-",
                "actual": matching.get("actual"),
                "actual_score": actual_score,
                "weight_ratio": weight_ratio,
            })

        rows.append({
            "periode": periode_label,
            "tanggal": tanggal,
            "actual_score": round(actual_score_total, 4),
            "metric_values": metric_values,
        })

    return rows


def _has_meaningful_descriptive_metric(metric_row):
    if not metric_row:
        return False
    stats = metric_row.get("descriptive_stats") or {}
    if any(_safe_float(stats.get(key)) != 0 for key in ("f_p50", "f_p15", "std_dev", "mean", "max")):
        return True
    for row in metric_row.get("projection_rows", []) or []:
        if any(_safe_float(row.get(key)) != 0 for key in ("p50", "p15", "stdev_f", "mean", "p80")):
            return True
    for row in metric_row.get("history_rows", []) or []:
        if _safe_float(row.get("actual")) != 0:
            return True
    return False


def _select_descriptive_metric(metric_results, target_metric_row=None):
    candidates = []
    if target_metric_row:
        candidates.append(target_metric_row)
    candidates.extend([
        row for row in metric_results
        if row is not target_metric_row
    ])

    for row in candidates:
        if _has_meaningful_descriptive_metric(row):
            return row
    return target_metric_row or (metric_results[0] if metric_results else None)



def _relative_diff_pct(value, benchmark):
    benchmark = _safe_float(benchmark)
    if benchmark == 0:
        return 0.0 if _safe_float(value) == 0 else None
    return (_safe_float(value) - benchmark) / benchmark * 100.0


def _validation_status(diff_pct, tolerance_pct):
    if diff_pct is None:
        return "INFO"
    return "PASS" if abs(diff_pct) <= float(tolerance_pct) else "REVIEW"


def _analytical_normal_sum_percentiles(*, actual_total, assumptions):
    """Analytical FY P5/P50/P95 for imported monthly Normal SUM assumptions.

    Independent assumptions keep the original V4.1 zero-floor safeguard.  A validated
    equicorrelation dependency model may explicitly disable zero truncation; in that
    case the annual sum is still Normal with covariance included analytically.
    """
    if not assumptions:
        return None

    dependency = _imported_dependency_config(assumptions)
    dependency_type = str(dependency.get("type") or "independent").lower()
    truncate_at_zero = bool(dependency.get("truncate_at_zero", True))
    rho = _safe_float(dependency.get("rho")) if dependency_type == "equicorrelation" else 0.0

    means = []
    sigmas = []
    for assumption in assumptions:
        distribution = (assumption.distribution_type or "normal").lower()
        if distribution != "normal":
            return None
        mean_value = _safe_float(assumption.mean_value)
        sigma = abs(_safe_float(assumption.stddev_value))
        if truncate_at_zero and sigma > 0 and mean_value / sigma < 5.0:
            return None
        means.append(mean_value)
        sigmas.append(sigma)

    mu = _safe_float(actual_total) + sum(means)
    variance = sum(value * value for value in sigmas)
    if dependency_type == "equicorrelation":
        if rho < 0:
            return None
        covariance_sum = sum(
            sigmas[i] * sigmas[j]
            for i in range(len(sigmas))
            for j in range(i + 1, len(sigmas))
        )
        variance += 2.0 * rho * covariance_sum
    elif dependency_type not in ("", "independent", "none"):
        return None

    sigma_total = math.sqrt(max(variance, 0.0))
    z95 = 1.6448536269514722
    return {
        "p5": mu - z95 * sigma_total,
        "p50": mu,
        "p95": mu + z95 * sigma_total,
        "mean": mu,
        "sigma": sigma_total,
        "floor_at_zero_material": bool(truncate_at_zero and any(
            sigma > 0 and mean / sigma < 5.0 for mean, sigma in zip(means, sigmas)
        )),
        "dependency_type": dependency_type,
        "correlation_rho": rho if dependency_type == "equicorrelation" else None,
        "truncate_at_zero": truncate_at_zero,
        "validation_basis": (
            "analytical_correlated_normal_sum"
            if dependency_type == "equicorrelation"
            else "analytical_normal_sum"
        ),
    }


def _analytical_normal_rate_percentiles(*, actual_sum, actual_count, assumptions):
    """Analytical P5/P50/P95 for a monthly arithmetic-mean RATE.

    Actual months are fixed and forecast months are independent Normal variables.
    The full-year rate is ``(sum(actual) + sum(forecast)) / total_months``.
    """
    if not assumptions or not actual_count:
        return None

    means = []
    sigmas = []
    for assumption in assumptions:
        distribution = (assumption.distribution_type or "normal").lower()
        if distribution != "normal":
            return None
        means.append(_safe_float(assumption.mean_value))
        sigmas.append(abs(_safe_float(assumption.stddev_value)))

    total_count = int(actual_count) + len(means)
    if total_count <= 0:
        return None
    mu = (_safe_float(actual_sum) + sum(means)) / total_count
    sigma_total = math.sqrt(sum(value * value for value in sigmas)) / total_count
    z95 = 1.6448536269514722
    return {
        "p5": mu - z95 * sigma_total,
        "p50": mu,
        "p95": mu + z95 * sigma_total,
        "mean": mu,
        "sigma": sigma_total,
        "aggregation_method": "arithmetic_mean_monthly",
    }


def _analytical_normal_probability_risk(*, analytical, target_value, direction):
    if not analytical or target_value in (None, ""):
        return None
    mu = _safe_float(analytical.get("mean"))
    sigma = abs(_safe_float(analytical.get("sigma")))
    target = _safe_float(target_value)
    if sigma <= 0:
        if direction == RiskMetric.DIRECTION_INCREASE:
            return 100.0 if mu > target else 0.0
        return 100.0 if mu < target else 0.0
    z = (target - mu) / sigma
    cdf = 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))
    if direction == RiskMetric.DIRECTION_INCREASE:
        return (1.0 - cdf) * 100.0
    return cdf * 100.0


def _build_imported_assumption_validation(metric_results, forecast_year, tolerance_pct=0.05):
    """Build auditable Crystal Ball comparison metadata from imported assumptions.

    The external benchmark is reference-only. ERM still calculates its own Monte Carlo
    result and stores the differences so Executive Risk can distinguish a validated
    imported model from the legacy history/SMA engine.
    """
    if not metric_results or not forecast_year:
        return {}, {}

    rows_by_id = {row.get("metric_id"): row for row in metric_results if row.get("metric_id")}
    metric_validations = []
    source_files = set()
    source_hashes = set()
    workbook_benchmark = {}
    checked_statuses = []

    for row in metric_results:
        metric_id = row.get("metric_id")
        assumptions = list(
            MonteCarloForecastAssumption.objects.filter(
                metric_id=metric_id,
                is_active=True,
                forecast_date__year=forecast_year,
            ).order_by("forecast_date", "id")
        )
        if not assumptions:
            continue
        assumption = assumptions[0]

        metadata = assumption.source_metadata or {}
        benchmark = metadata.get("benchmark") or {}
        metric_tolerance_pct = _safe_float(metadata.get("validation_tolerance_pct") or tolerance_pct)
        if metadata.get("workbook_benchmark"):
            workbook_benchmark = metadata.get("workbook_benchmark") or workbook_benchmark
        if assumption.source_file:
            source_files.add(assumption.source_file)
        if assumption.source_sha256:
            source_hashes.add(assumption.source_sha256)

        analytical = None
        validation_basis = "stochastic_run"
        if row.get("aggregation_type") == RiskMetric.AGGREGATION_SUM:
            analytical = _analytical_normal_sum_percentiles(
                actual_total=row.get("actual_total"),
                assumptions=assumptions,
            )
            if analytical is not None:
                validation_basis = analytical.get("validation_basis") or "analytical_normal_sum"
        elif row.get("aggregation_type") == RiskMetric.AGGREGATION_RATE:
            stats = row.get("descriptive_stats") or {}
            analytical = _analytical_normal_rate_percentiles(
                actual_sum=stats.get("actual_sum"),
                actual_count=stats.get("actual_count"),
                assumptions=assumptions,
            )
            if analytical is not None:
                validation_basis = "analytical_normal_rate"

        percentile_rows = []
        analytical_rows = []
        for result_key, benchmark_key, label in (
            ("p5_total", "p5", "P5"),
            ("p50_total", "p50", "P50"),
            ("p95_total", "p95", "P95"),
        ):
            benchmark_value = benchmark.get(benchmark_key)
            if benchmark_value in (None, ""):
                continue
            erm_value = _safe_float(row.get(result_key))
            cb_value = _safe_float(benchmark_value)
            diff_pct = _relative_diff_pct(erm_value, cb_value)
            sampling_status = _validation_status(diff_pct, metric_tolerance_pct)

            # Model-form validation takes precedence when the assumptions form an
            # analytically equivalent independent Normal SUM and zero-floor is
            # immaterial. The stochastic 10k result remains visible as a diagnostic.
            validation_status = sampling_status
            analytical_value = None
            analytical_diff_pct = None
            if analytical is not None:
                analytical_value = _safe_float(analytical[benchmark_key])
                analytical_diff_pct = _relative_diff_pct(analytical_value, cb_value)
                validation_status = _validation_status(analytical_diff_pct, metric_tolerance_pct)
                analytical_rows.append({
                    "percentile": label,
                    "analytical_value": analytical_value,
                    "benchmark_value": cb_value,
                    "diff_pct": analytical_diff_pct,
                    "status": validation_status,
                })

            checked_statuses.append(validation_status)
            percentile_rows.append({
                "percentile": label,
                "erm_value": erm_value,
                "benchmark_value": cb_value,
                "diff_pct": diff_pct,
                "status": validation_status,
                "sampling_status": sampling_status,
                "analytical_value": analytical_value,
                "analytical_diff_pct": analytical_diff_pct,
                "validation_basis": validation_basis,
            })

        probability_validation = None
        probability_benchmark = benchmark.get("probability_risk")
        probability_target = benchmark.get("target")
        if (
            analytical is not None
            and probability_benchmark not in (None, "")
            and probability_target not in (None, "")
        ):
            analytical_probability = _analytical_normal_probability_risk(
                analytical=analytical,
                target_value=probability_target,
                direction=row.get("direction") or RiskMetric.DIRECTION_INCREASE,
            )
            benchmark_probability = _safe_float(probability_benchmark)
            diff_pp = analytical_probability - benchmark_probability
            probability_status = "PASS" if abs(diff_pp) <= 0.10 else "REVIEW"
            checked_statuses.append(probability_status)
            probability_validation = {
                "analytical_probability_risk": analytical_probability,
                "benchmark_probability_risk": benchmark_probability,
                "benchmark_target": _safe_float(probability_target),
                "diff_percentage_point": diff_pp,
                "tolerance_percentage_point": 0.10,
                "status": probability_status,
            }

        metric_validations.append({
            "metric_id": metric_id,
            "metric_name": row.get("metric_name"),
            "unit": row.get("unit") or "",
            "source_type": assumption.source_type,
            "source_file": assumption.source_file,
            "source_sha256": assumption.source_sha256,
            "validation_basis": validation_basis,
            "validation_tolerance_pct": metric_tolerance_pct,
            "dependency_model": metadata.get("dependency_model") or {},
            "analytical": analytical,
            "percentiles": percentile_rows,
            "analytical_percentiles": analytical_rows,
            "probability_validation": probability_validation,
        })

    derived_ratios = []
    ratio_metrics = RiskMetric.objects.filter(
        aggregation_type=RiskMetric.AGGREGATION_RATIO,
        ratio_numerator_metric_id__in=rows_by_id.keys(),
        ratio_denominator_metric_id__in=rows_by_id.keys(),
        is_active=True,
    ).select_related("ratio_numerator_metric", "ratio_denominator_metric", "corporate_risk_item")

    hjr_benchmark = workbook_benchmark.get("hjr") or {}
    for ratio_metric in ratio_metrics:
        numerator = rows_by_id.get(ratio_metric.ratio_numerator_metric_id)
        denominator = rows_by_id.get(ratio_metric.ratio_denominator_metric_id)
        if not numerator or not denominator:
            continue

        percentile_rows = []
        for key, benchmark_key, label in (
            ("p5_total", "p5", "P5"),
            ("p50_total", "p50", "P50"),
            ("p95_total", "p95", "P95"),
        ):
            den = _safe_float(denominator.get(key))
            erm_value = _safe_float(numerator.get(key)) / den if den else None
            benchmark_value = hjr_benchmark.get(benchmark_key)
            diff_pct = None
            status = "INFO"
            if erm_value is not None and benchmark_value not in (None, ""):
                diff_pct = _relative_diff_pct(erm_value, benchmark_value)
                status = _validation_status(diff_pct, tolerance_pct)
                checked_statuses.append(status)
            percentile_rows.append({
                "percentile": label,
                "erm_value": erm_value,
                "benchmark_value": _safe_float(benchmark_value) if benchmark_value not in (None, "") else None,
                "diff_pct": diff_pct,
                "status": status,
            })

        erm_target = ratio_metric.effective_target_value
        cb_target = hjr_benchmark.get("target")
        target_note = ""
        if erm_target not in (None, "") and cb_target not in (None, ""):
            if abs(_safe_float(erm_target) - _safe_float(cb_target)) > 1e-9:
                target_note = (
                    "Target ERM dipertahankan dan berbeda dari target referensi workbook; "
                    "perbedaan target tidak mengubah validasi percentile model."
                )

        derived_ratios.append({
            "metric_id": ratio_metric.id,
            "metric_name": ratio_metric.name,
            "corporate_risk_item_id": ratio_metric.corporate_risk_item_id,
            "aggregation_type": ratio_metric.aggregation_type,
            "numerator_metric_id": ratio_metric.ratio_numerator_metric_id,
            "denominator_metric_id": ratio_metric.ratio_denominator_metric_id,
            "target_erm": _safe_float(erm_target) if erm_target not in (None, "") else None,
            "target_benchmark": _safe_float(cb_target) if cb_target not in (None, "") else None,
            "target_note": target_note,
            "percentiles": percentile_rows,
        })

    if not checked_statuses:
        overall_status = "NOT_AVAILABLE"
    elif any(status == "REVIEW" for status in checked_statuses):
        overall_status = "REVIEW"
    else:
        overall_status = "PASS"

    validation = {
        "type": "external_benchmark_validation",
        "source": "Crystal Ball",
        "status": overall_status,
        "tolerance_pct": float(tolerance_pct),
        "method_note": (
            "For supported imported Normal models, deterministic analytical validation is used "
            "when model-form equivalence is available. SUM supports independent Normal assumptions "
            "and validated equicorrelation dependency metadata; RATE uses the arithmetic mean of "
            "fixed actual months plus independent Normal forecast months. The 10,000-trial Monte "
            "Carlo percentiles remain visible as sampling diagnostics and may differ by RNG seed. "
            "Per-metric validation tolerance may be supplied by audited source metadata for sampled "
            "external tail benchmarks."
        ),
        "source_files": sorted(source_files),
        "source_sha256": sorted(source_hashes),
        "metric_validations": metric_validations,
        "derived_ratios": derived_ratios,
    }

    # Executive impact is deliberately derived from a monetary SUM metric when available.
    # Do not overwrite legacy potential_loss; keep this explicit in simulation metadata.
    monetary_row = next(
        (
            row for row in metric_results
            if (row.get("unit") or "").strip().lower().startswith("rp")
            and row.get("target_value") not in (None, "")
            and row.get("aggregation_type") == RiskMetric.AGGREGATION_SUM
        ),
        None,
    )
    executive = {
        "validation_status": overall_status,
        "probability_not_achieve_target": None,
        "impact_metric_id": None,
        "impact_metric_name": "",
        "impact_worst_case": None,
        "impact_baseline": None,
        "impact_best_case": None,
    }
    if monetary_row:
        target = _safe_float(monetary_row.get("target_value"))
        direction = monetary_row.get("direction")

        def impact(projected):
            projected = _safe_float(projected)
            if direction == RiskMetric.DIRECTION_INCREASE:
                return max(projected - target, 0.0)
            return max(target - projected, 0.0)

        worst_key = "p95_total" if direction == RiskMetric.DIRECTION_INCREASE else "p5_total"
        best_key = "p5_total" if direction == RiskMetric.DIRECTION_INCREASE else "p95_total"
        executive.update({
            "impact_metric_id": monetary_row.get("metric_id"),
            "impact_metric_name": monetary_row.get("metric_name"),
            "impact_direction": direction,
            "impact_worst_case_percentile": "P95" if direction == RiskMetric.DIRECTION_INCREASE else "P5",
            "impact_worst_case": impact(monetary_row.get(worst_key)),
            "impact_baseline": impact(monetary_row.get("p50_total")),
            "impact_best_case": impact(monetary_row.get(best_key)),
        })

    return validation, executive


def run_multi_metric_monte_carlo_for_korporat_item(
    item,
    forecast_periode,
    months_ahead=9,
    n_simulations=10000,
    scenario_percentile=80,
    distribution_type="normal",
    selected_distribution_justification="",
    simulation_mode="history_sma",
    rng_seed=None,
):
    n_simulations = int(n_simulations or 10000)
    if n_simulations < 1000:
        raise ValueError("Monte Carlo Trials minimal 1,000. Rekomendasi 10,000 trials untuk hasil yang lebih stabil.")

    metrics = list(
        RiskMetric.objects.filter(
            corporate_risk_item=item,
            is_active=True,
        ).order_by("name")
    )

    if not metrics:
        raise ValueError("Belum ada Risk Metric aktif untuk risiko ini.")

    imported_excluded_metrics = []
    if simulation_mode == "imported_assumptions":
        imported_year = (
            forecast_periode.tanggal_mulai.year
            if getattr(forecast_periode, "tanggal_mulai", None)
            else None
        )
        assumption_metric_ids = set(
            MonteCarloForecastAssumption.objects.filter(
                metric__corporate_risk_item=item,
                is_active=True,
                forecast_date__year=imported_year,
            ).values_list("metric_id", flat=True)
        )
        imported_excluded_metrics = [
            {"metric_id": metric.id, "metric_name": metric.name}
            for metric in metrics
            if metric.id not in assumption_metric_ids
        ]
        metrics = [metric for metric in metrics if metric.id in assumption_metric_ids]
        if not metrics:
            raise ValueError("Belum ada Risk Metric aktif yang memiliki imported forecast assumptions.")

    metric_results = []
    cop_simulations = {}
    hjr_input_cache = {}
    total_weight = sum([_safe_float(m.weight) for m in metrics])
    target_analysis = {}

    if total_weight <= 0:
        total_weight = len(metrics)

    for metric_index, metric in enumerate(metrics):
        histories = list(
            MonteCarloMetricHistory.objects.filter(
                metric=metric,
                tanggal_data__lte=forecast_periode.tanggal_selesai,
            )
            .exclude(status=MonteCarloMetricHistory.STATUS_UNUPDATED)
            .select_related("periode")
            .order_by("tanggal_data", "id")
        )

        if _is_hjr_ratio_metric(metric):
            if simulation_mode != "history_sma":
                raise ValueError("HJR ratio saat ini memakai history_sma; imported assumptions perlu model rasio tersendiri.")
            histories, hjr_input_cache[metric.pk] = _hjr_ratio_inputs(metric, forecast_periode)

        if len(histories) < 3:
            raise ValueError(
                f"Data histori untuk metric '{metric.name}' belum cukup. Minimal 3 periode."
            )

        values = [_safe_float(h.metric_value) for h in histories]
        distribution_recommendation = recommend_monte_carlo_distribution(values)
        last_actual = values[-1]
        history_target = _latest_target_from_histories(histories)
        metric_target = metric.effective_target_value
        if metric_target in (None, ""):
            metric_target = history_target
        forecast_year = (
            forecast_periode.tanggal_mulai.year
            if getattr(forecast_periode, "tanggal_mulai", None)
            else None
        )
        actual_ytd_values = [
            _safe_float(h.metric_value)
            for h in histories
            if h.tanggal_data
            and forecast_year
            and h.tanggal_data.year == forecast_year
            and h.tanggal_data <= forecast_periode.tanggal_selesai
        ]
        if _is_cop_position_metric(metric) and simulation_mode != "history_sma":
            raise ValueError("COP posisi memakai history_sma; imported assumptions perlu model posisi terpisah.")
        actual_ytd_total = sum(actual_ytd_values)
        # Bug 3: fallback salah — jangan menjumlahkan seluruh histori
        if actual_ytd_total <= 0:
            actual_ytd_total = _safe_float(values[-1]) if values else 0.0

        if _is_hjr_ratio_metric(metric):
            simulation = _simulate_hjr_ratio(hjr_input_cache[metric.pk], n_simulations, rng_seed, distribution_type)
        elif simulation_mode == "imported_assumptions":
            if metric.aggregation_type not in (
                RiskMetric.AGGREGATION_SUM,
                RiskMetric.AGGREGATION_RATE,
            ):
                raise ValueError(
                    f"Imported assumptions mendukung metric SUM dan RATE; "
                    f"Metric '{metric.name}' bertipe {metric.aggregation_type}."
                )
            last_history_date = histories[-1].tanggal_data
            assumptions = list(
                MonteCarloForecastAssumption.objects.filter(
                    metric=metric,
                    is_active=True,
                    forecast_date__gt=last_history_date,
                    forecast_date__year=forecast_year,
                ).order_by("forecast_date", "id")
            )
            if not assumptions:
                raise ValueError(
                    f"Imported forecast assumptions untuk metric '{metric.name}' tidak ditemukan "
                    f"setelah {last_history_date}."
                )
            metric_seed = None if rng_seed is None else int(rng_seed) + metric_index
            if metric.aggregation_type == RiskMetric.AGGREGATION_RATE:
                simulation = _simulate_rate_from_imported_assumptions(
                    actual_values=actual_ytd_values,
                    assumptions=assumptions,
                    n_simulations=n_simulations,
                    rng_seed=metric_seed,
                )
            else:
                simulation = _simulate_metric_from_imported_assumptions(
                    actual_total=actual_ytd_total,
                    assumptions=assumptions,
                    n_simulations=n_simulations,
                    rng_seed=metric_seed,
                )
        else:
            # Legacy/default mode remains unchanged.
            simulation = _simulate_metric(
                values=values,
                months_ahead=_cop_forecast_horizon(metric, histories, forecast_periode, months_ahead),
                n_simulations=n_simulations,
                actual_total=actual_ytd_total,
                # COP_NORMAL_OVERRIDE_MULTI_V2
                distribution_type="normal" if _is_cop_position_metric(metric) else distribution_type,
                sma_window=3,
                end_of_period=_is_cop_position_metric(metric),
                rng_seed=rng_seed,
            )

        if _is_cop_position_metric(metric) or _is_hjr_ratio_metric(metric):
            cop_simulations[metric.pk] = simulation

        weight = _safe_float(metric.weight)
        weight_ratio = weight / total_weight if total_weight else 0

        mean_score = _normalize_metric_score(
            metric=metric,
            projected_value=simulation["full_year_expected"],
            last_actual_value=last_actual,
        )

        p80_score = _normalize_metric_score(
            metric=metric,
            projected_value=simulation["p80_total"],
            last_actual_value=last_actual,
        )

        scenario_key = f"p{scenario_percentile}_total"
        scenario_total = simulation.get(scenario_key, simulation["p80_total"])

        scenario_score = _normalize_metric_score(
            metric=metric,
            projected_value=scenario_total,
            last_actual_value=last_actual,
        )

        enriched_projection_rows = []

        for projection in simulation["projection_rows"]:
            mean_month_score = _normalize_metric_score(
                metric=metric,
                projected_value=projection.get("mean"),
                last_actual_value=last_actual,
            )

            p20_month_score = _normalize_metric_score(
                metric=metric,
                projected_value=projection.get("p20"),
                last_actual_value=last_actual,
            )

            p40_month_score = _normalize_metric_score(
                metric=metric,
                projected_value=projection.get("p40"),
                last_actual_value=last_actual,
            )

            p60_month_score = _normalize_metric_score(
                metric=metric,
                projected_value=projection.get("p60"),
                last_actual_value=last_actual,
            )

            p80_month_score = _normalize_metric_score(
                metric=metric,
                projected_value=projection.get("p80"),
                last_actual_value=last_actual,
            )

            enriched_projection_rows.append({
                **projection,
                "mean_score": mean_month_score,
                "p20_score": p20_month_score,
                "p40_score": p40_month_score,
                "p60_score": p60_month_score,
                "p80_score": p80_month_score,
            })

        metric_results.append({
            "metric_id": metric.id,
            "metric_name": metric.name,
            "unit": metric.unit,
            "direction": metric.direction,
            "aggregation_type": metric.aggregation_type,
            **({"simulation_distribution_type": "normal"} if _is_cop_position_metric(metric) else {}),
            **({"simulation_distribution_type": distribution_type} if _is_hjr_ratio_metric(metric) else {}),
            "simulation_mode": simulation_mode,
            "weight": weight,
            "weight_ratio": weight_ratio,
            "is_target_metric": metric.is_target_metric,
            "rkap_item_id": metric.rkap_item_id,
            "rkap_item_label": str(metric.rkap_item) if metric.rkap_item_id else "",
            "target_value": _safe_float(metric_target) if metric_target not in (None, "") else None,
            "average_selling_price": _safe_float(metric.average_selling_price),
            "risk_appetite_threshold": _safe_float(metric.risk_appetite_threshold),
            "risk_appetite_value": (
                _safe_float(metric.risk_appetite_value)
                if metric.risk_appetite_value not in (None, "")
                else None
            ),
            "last_actual": last_actual,
            "distribution_recommendation": {
                "recommended": distribution_recommendation.get("recommended"),
                "recommended_label": distribution_recommendation.get("recommended_label"),
                "history_count": distribution_recommendation.get("history_count"),
                "growth_mean": distribution_recommendation.get("growth_mean"),
                "growth_std": distribution_recommendation.get("growth_std"),
                "reason_summary": distribution_recommendation.get("reason_summary"),
                "reason_detail": distribution_recommendation.get("reason_detail"),
                "limitations": distribution_recommendation.get("limitations"),
                "confidence": distribution_recommendation.get("confidence"),
                "data_quality_warnings": distribution_recommendation.get("data_quality_warnings", []),
                "alternative_distributions": distribution_recommendation.get("alternative_distributions", []),
            },

            "history_rows": [
                {
                    "periode": str(h.periode) if h.periode else "-",
                    "tanggal": h.tanggal_data.isoformat() if h.tanggal_data else None,
                    "actual": _safe_float(h.metric_value),
                    "actual_score": _normalize_metric_score(
                        metric=metric,
                        projected_value=_safe_float(h.metric_value),
                        last_actual_value=last_actual,
                    ),
                }
                for h in histories
            ],

            "mean_score": mean_score,
            "p80_score": p80_score,

            "scenario_score": scenario_score,
            "scenario_total": scenario_total,
            "scenario_percentile": scenario_percentile,

            "actual_total": simulation["actual_total"],
            "future_mean_total": simulation["future_mean_total"],
            "full_year_expected": simulation["full_year_expected"],
            "p5_total": simulation["p5_total"],
            "p50_total": simulation["p50_total"],
            "p80_total": simulation["p80_total"],
            "p95_total": simulation["p95_total"],
            "projection_rows": enriched_projection_rows,
            # descriptive_stats dari _simulate_metric (untuk Tahap 2)
            "descriptive_stats": simulation.get("descriptive_stats", {}),
        })

        if not target_analysis and metric.is_target_metric:
            target_analysis = _build_target_analysis(
                simulation_totals=simulation["simulation_totals"],
                target_value=metric_target,
                actual_total=simulation["actual_total"],
                average_selling_price=metric.average_selling_price,
                risk_appetite_threshold=metric.risk_appetite_threshold,
                risk_appetite_value=metric.risk_appetite_value,
                direction=metric.direction or RiskMetric.DIRECTION_DECREASE,
            )

    if not target_analysis:
        for metric_row in metric_results:
            if metric_row.get("target_value") not in (None, ""):
                metric_obj = next(
                    (m for m in metrics if m.id == metric_row.get("metric_id")),
                    None,
                )
                histories = list(
                    MonteCarloMetricHistory.objects.filter(metric=metric_obj)
                    .filter(tanggal_data__lte=forecast_periode.tanggal_selesai)
                    .exclude(status=MonteCarloMetricHistory.STATUS_UNUPDATED)
                    .select_related("periode")
                    .order_by("tanggal_data", "id")
                )

                if _is_cop_position_metric(metric_obj) or _is_hjr_ratio_metric(metric_obj):
                    simulation = cop_simulations[metric_obj.pk]
                elif simulation_mode == "imported_assumptions":
                    assumptions = list(
                        MonteCarloForecastAssumption.objects.filter(
                            metric=metric_obj,
                            is_active=True,
                            forecast_date__gt=histories[-1].tanggal_data,
                            forecast_date__year=forecast_year,
                        ).order_by("forecast_date", "id")
                    )
                    if metric_obj.aggregation_type == RiskMetric.AGGREGATION_RATE:
                        actual_rate_values = [
                            _safe_float(h.metric_value)
                            for h in histories
                            if h.tanggal_data
                            and h.tanggal_data.year == forecast_year
                            and h.tanggal_data <= forecast_periode.tanggal_selesai
                        ]
                        simulation = _simulate_rate_from_imported_assumptions(
                            actual_values=actual_rate_values,
                            assumptions=assumptions,
                            n_simulations=n_simulations,
                            rng_seed=rng_seed,
                        )
                    else:
                        simulation = _simulate_metric_from_imported_assumptions(
                            actual_total=metric_row.get("actual_total"),
                            assumptions=assumptions,
                            n_simulations=n_simulations,
                            rng_seed=rng_seed,
                        )
                else:
                    simulation = _simulate_metric(
                        values=[_safe_float(h.metric_value) for h in histories],
                        months_ahead=months_ahead,
                        n_simulations=n_simulations,
                        actual_total=metric_row.get("actual_total"),
                        distribution_type=distribution_type,
                        sma_window=3,
                    )
                target_analysis = _build_target_analysis(
                    simulation_totals=simulation["simulation_totals"],
                    target_value=metric_row.get("target_value"),
                    actual_total=simulation["actual_total"],
                    average_selling_price=metric_row.get("average_selling_price"),
                    risk_appetite_threshold=metric_row.get("risk_appetite_threshold"),
                    risk_appetite_value=metric_row.get("risk_appetite_value"),
                    direction=metric_row.get("direction") or RiskMetric.DIRECTION_DECREASE,
                )
                break

    distribution_counts = {}
    confidence_rank = {"Low": 1, "Medium": 2, "High": 3}
    aggregate_warnings = [
        "Simulasi multi metric saat ini memakai satu model distribusi global untuk beberapa metric. Rekomendasi agregat adalah kompromi; karakter tiap metric tetap perlu ditinjau."
    ]
    metric_distribution_analyses = []
    for metric_row in metric_results:
        recommendation = metric_row.get("distribution_recommendation", {})
        recommended = recommendation.get("recommended") or "empirical"
        distribution_counts[recommended] = distribution_counts.get(recommended, 0) + 1
        aggregate_warnings.extend(recommendation.get("data_quality_warnings") or [])
        metric_distribution_analyses.append({
            "metric_id": metric_row.get("metric_id"),
            "metric_name": metric_row.get("metric_name"),
            "recommended_distribution": recommended,
            "recommended_label": recommendation.get("recommended_label"),
            "data_count": recommendation.get("history_count"),
            "mean_growth": recommendation.get("growth_mean"),
            "std_growth": recommendation.get("growth_std"),
            "reason_summary": recommendation.get("reason_summary"),
            "reason_detail": recommendation.get("reason_detail"),
            "limitations": recommendation.get("limitations"),
            "confidence": recommendation.get("confidence"),
            "warnings": recommendation.get("data_quality_warnings") or [],
            "alternative_distributions": recommendation.get("alternative_distributions") or [],
        })

    recommended_distribution = "empirical"
    if distribution_counts:
        recommended_distribution = sorted(
            distribution_counts.items(),
            key=lambda item: (-item[1], item[0]),
        )[0][0]
    selected_recommendations = [
        row for row in metric_distribution_analyses
        if row.get("recommended_distribution") == recommended_distribution
    ]
    aggregate_confidence = "Low"
    if selected_recommendations:
        lowest_rank = min(
            confidence_rank.get(row.get("confidence") or "Low", 1)
            for row in selected_recommendations
        )
        aggregate_confidence = next(
            label for label, rank in confidence_rank.items()
            if rank == lowest_rank
        )
    aggregate_profile = recommend_monte_carlo_distribution([
        row.get("last_actual") for row in metric_results
    ])
    aggregate_reason_summary = (
        f"Mayoritas metric aktif merekomendasikan {_distribution_label(recommended_distribution)} "
        f"({distribution_counts.get(recommended_distribution, 0)} dari {len(metric_results)} metric)."
    )
    aggregate_reason_detail = (
        aggregate_reason_summary
        + " Pilihan global harus dibaca sebagai kompromi karena setiap metric dapat memiliki karakter distribusi berbeda. "
        + (aggregate_profile.get("reason_detail") or "")
    )
    aggregate_limitations = (
        "Satu distribusi global dapat kurang akurat bila metric memiliki bentuk data berbeda. "
        "Untuk presisi lebih tinggi, distribusi per metric perlu diimplementasikan pada fase refactor berikutnya."
    )
    aggregate_warnings = list(dict.fromkeys(warning for warning in aggregate_warnings if warning))

    composite_score = sum([
        row["mean_score"] * row["weight_ratio"]
        for row in metric_results
    ])

    p80_score = sum([
        row["p80_score"] * row["weight_ratio"]
        for row in metric_results
    ])

    scenario_score = sum([
        row["scenario_score"] * row["weight_ratio"]
        for row in metric_results
    ])

    multi_metric_history_rows = _build_multi_metric_history_rows(metric_results)
    multi_metric_projection_rows = _build_multi_metric_projection_rows(metric_results)
    target_metric_row = next(
        (
            row for row in metric_results
            if row.get("is_target_metric") and row.get("target_value") not in (None, "")
        ),
        None,
    )
    if target_metric_row is None:
        target_metric_row = next(
            (row for row in metric_results if row.get("target_value") not in (None, "")),
            None,
        )
    target_projection_rows = []

    last_history_date = None

    for metric_row in metric_results:
        history_rows = metric_row.get("history_rows", [])
        if history_rows:
            tanggal = history_rows[-1].get("tanggal")
            if tanggal:
                from datetime import date
                parsed_date = date.fromisoformat(tanggal)
                if last_history_date is None or parsed_date > last_history_date:
                    last_history_date = parsed_date

    for idx, row in enumerate(multi_metric_projection_rows):
        if last_history_date:
            forecast_date = last_history_date + relativedelta(months=idx + 1)
            row["bulan"] = _format_month_year_id(forecast_date)
        else:
            row["bulan"] = f"Bulan-{idx + 1}"

    if target_metric_row:
        for idx, row in enumerate(target_metric_row.get("projection_rows", [])):
            if last_history_date:
                forecast_date = last_history_date + relativedelta(months=idx + 1)
                bulan = _format_month_year_id(forecast_date)
            else:
                bulan = f"Bulan-{idx + 1}"
            target_projection_rows.append({
                "bulan_index": idx + 1,
                "bulan": bulan,
                "metric_name": target_metric_row.get("metric_name"),
                "forecast_median": row.get("p50"),
                "forecast_p15": row.get("p15"),
                "stdev_f": row.get("stdev_f"),
                "mean": row.get("mean"),
                "p20": row.get("p20"),
                "p40": row.get("p40"),
                "p60": row.get("p60"),
                "p80": row.get("p80"),
            })

    chart_series = {
        "labels": [
            row.get("bulan") or f"Bulan-{row.get('bulan_index')}"
            for row in multi_metric_projection_rows
        ],
        "mean": [
            row.get("mean_score", 0)
            for row in multi_metric_projection_rows
        ],
        "p20": [
            row.get("p20_score", 0)
            for row in multi_metric_projection_rows
        ],
        "p40": [
            row.get("p40_score", 0)
            for row in multi_metric_projection_rows
        ],
        "p60": [
            row.get("p60_score", 0)
            for row in multi_metric_projection_rows
        ],
        "p80": [
            row.get("p80_score", 0)
            for row in multi_metric_projection_rows
        ],
    }
    # Tahap 2: tampilkan deskriptif prediksi sebelum simulasi (Excel-style)
    # Ambil descriptive rows dari metric target (jika ada), jika tidak: dari metric pertama.
    descriptive_projection_rows = []
    descriptive_stats = {}
    source_metric_for_descriptive = _select_descriptive_metric(metric_results, target_metric_row)
    if source_metric_for_descriptive and source_metric_for_descriptive.get("projection_rows"):
        # projection_rows untuk metric hasil berisi mean_score/p15_score dst; tapi yang kita butuhkan F P50/F P15/Std Dev
        # untuk UI Excel: gunakan proyeksi mentah dari _simulate_metric tersimpan di simulation snapshot per metric.
        # Karena sekarang projection_rows metric_results adalah score-normalized, kita bangun ulang berdasarkan stdev_f yang tersimpan di projection_rows.
        for idx, row in enumerate(source_metric_for_descriptive.get("projection_rows", [])):
            if last_history_date:
                forecast_date = last_history_date + relativedelta(months=idx + 1)
                bulan = _format_month_year_id(forecast_date)
            else:
                bulan = f"Bulan-{idx + 1}"
            descriptive_projection_rows.append({
                "bulan_index": idx + 1,
                "bulan": bulan,
                "f_p50": row.get("p50"),
                "f_p15": row.get("p15"),
                "std_dev": row.get("stdev_f"),
                "mean": row.get("mean"),
            })
        descriptive_stats = source_metric_for_descriptive.get("descriptive_stats", {}) or {}
        descriptive_stats["source_metric_name"] = source_metric_for_descriptive.get("metric_name") or "-"

    if target_analysis:
        chart_series["target_distribution"] = target_analysis.get("distribution_sample", [])
        chart_series["target_distribution_total_simulation"] = target_analysis.get("total_simulation") or n_simulations
        chart_series["target_value"] = target_analysis.get("target_value")
        chart_series["target_monthly_projection"] = target_projection_rows

    # Dampak mengikuti arah risiko target metric:
    # decrease -> shortfall = target - projected (worst P5)
    # increase -> excess    = projected - target (worst P95)
    dampak_best_case = None
    dampak_base_case = None
    dampak_worst_case = None
    if target_analysis:
        target_val = _safe_float(target_analysis.get("target_value"))
        target_direction = (
            (target_metric_row or {}).get("direction")
            or RiskMetric.DIRECTION_DECREASE
        )

        def target_impact(projected):
            projected = _safe_float(projected)
            if target_direction == RiskMetric.DIRECTION_INCREASE:
                return max(projected - target_val, 0.0)
            return max(target_val - projected, 0.0)

        dampak_best_case = target_impact(target_analysis.get("best_case_value"))
        dampak_base_case = target_impact(target_analysis.get("baseline_value"))
        dampak_worst_case = target_impact(target_analysis.get("worst_case_value"))

    imported_validation = {}
    executive_risk_metadata = {}
    if simulation_mode == "imported_assumptions":
        imported_validation, executive_risk_metadata = _build_imported_assumption_validation(
            metric_results=metric_results,
            forecast_year=forecast_year,
            tolerance_pct=0.05,
        )
        executive_risk_metadata.update({
            "probability_achieve_target": target_analysis.get("probability_achieve_target"),
            "probability_not_achieve_target": target_analysis.get("probability_not_achieve_target"),
            "headline_target_metric_id": target_metric_row.get("metric_id") if target_metric_row else None,
            "headline_target_metric_name": target_metric_row.get("metric_name") if target_metric_row else "",
            "headline_forecast_p50": target_metric_row.get("p50_total") if target_metric_row else None,
            # Keep legacy explicit percentile fields for backward compatibility.
            "headline_worst_case_p5": target_metric_row.get("p5_total") if target_metric_row else None,
            "headline_best_case_p95": target_metric_row.get("p95_total") if target_metric_row else None,
            # Direction-aware fields used by Executive Risk V4+.
            "headline_direction": target_metric_row.get("direction") if target_metric_row else None,
            "headline_worst_case": target_analysis.get("worst_case_value"),
            "headline_worst_case_percentile": target_analysis.get("worst_case_percentile"),
            "headline_best_case": target_analysis.get("best_case_value"),
            "headline_best_case_percentile": target_analysis.get("best_case_percentile"),
        })

    status_hasil = _status_from_score(scenario_score)

    result = _replace_result(
        MultiMetricMonteCarloResult,
        {
            "corporate_risk_item": item,
            "forecast_periode": forecast_periode,
        },
        {
            "composite_score": _decimal_18(composite_score) or Decimal("0"),
            "p80_score": _decimal_18(p80_score) or Decimal("0"),
            "forecast_total": _decimal(target_analysis.get("forecast_total")),
            "target_value": _decimal(target_analysis.get("target_value")),
            "target_gap": _decimal(target_analysis.get("target_gap")) or Decimal("0"),
            "average_selling_price": _decimal(target_analysis.get("average_selling_price")) or Decimal("0"),
            "potential_loss": _decimal(target_analysis.get("potential_loss")) or Decimal("0"),
            "dampak_best_case": _decimal(dampak_best_case),
            "dampak_base_case": _decimal(dampak_base_case),
            "dampak_worst_case": _decimal(dampak_worst_case),
            "probability_achieve_target": _decimal_probability(target_analysis.get("probability_achieve_target")),
            "probability_not_achieve_target": _decimal_probability(target_analysis.get("probability_not_achieve_target")),
            "target_status": target_analysis.get("target_status", ""),
            "risk_status": target_analysis.get("risk_status", ""),
            "worst_case_value": _decimal(target_analysis.get("worst_case_value")),
            "baseline_value": _decimal(target_analysis.get("baseline_value")),
            "best_case_value": _decimal(target_analysis.get("best_case_value")),
            "var_95": _decimal(target_analysis.get("var_95")) or Decimal("0"),
            "requires_mitigation": bool(target_analysis.get("requires_mitigation", False)),
            "status_hasil": status_hasil,
            "distribution_type": distribution_type,
            "recommended_distribution": recommended_distribution,
            "distribution_reason_summary": aggregate_reason_summary,
            "distribution_reason_detail": aggregate_reason_detail,
            "distribution_limitations": aggregate_limitations,
            "distribution_confidence": aggregate_confidence,
            "distribution_data_quality_warnings": aggregate_warnings,
            "selected_distribution": distribution_type,
            "selected_distribution_justification": selected_distribution_justification or "",
            "metric_snapshot": {
                "metrics": metric_results,
                "distribution_analyses": metric_distribution_analyses,
            },
            "simulation_snapshot": {
                "months_ahead": months_ahead,
                "n_simulations": n_simulations,
                "simulation_mode": simulation_mode,
                "rng_seed": rng_seed,
                "scenario_percentile": scenario_percentile,
                "distribution_type": distribution_type,
                "recommended_distribution": recommended_distribution,
                "distribution_analysis": {
                    "recommended_distribution": recommended_distribution,
                    "recommended_label": _distribution_label(recommended_distribution),
                    "selected_distribution": distribution_type,
                    "selected_distribution_label": _distribution_label(distribution_type),
                    "reason_summary": aggregate_reason_summary,
                    "reason_detail": aggregate_reason_detail,
                    "limitations": aggregate_limitations,
                    "confidence": aggregate_confidence,
                    "warnings": aggregate_warnings,
                    "metric_analyses": metric_distribution_analyses,
                    "selected_distribution_justification": selected_distribution_justification or "",
                },
                "composite_score": composite_score,
                "p80_score": p80_score,
                "scenario_score": scenario_score,
                "status_hasil": status_hasil,
                "target_analysis": target_analysis,
                "target_projection_rows": target_projection_rows,
                "external_validation": imported_validation,
                "executive_risk": executive_risk_metadata,
                "excluded_metrics_without_imported_assumptions": imported_excluded_metrics,
                # Tahap 1
                "history_rows": multi_metric_history_rows,
                # Tahap 2
                "descriptive_projection_rows": descriptive_projection_rows,
                "descriptive_stats": descriptive_stats,
                # Multi metric projection (untuk grafik & score bulanan)
                "projection_rows": multi_metric_projection_rows,
                "chart_series": chart_series,
            },
        },
    )

    return result


@dataclass
class MonteCarloComputation:
    mean_value: float
    p50_value: float
    p80_value: float
    p90_value: float
    min_value: float
    max_value: float
    probability_meet_target: float | None
    status_hasil: str
    history_snapshot: list[dict[str, Any]]
    simulation_snapshot: dict[str, Any]


def percentile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    if len(values) == 1:
        return float(values[0])

    values = sorted(float(v) for v in values)
    k = (len(values) - 1) * q
    f = math.floor(k)
    c = math.ceil(k)

    if f == c:
        return values[int(k)]

    d0 = values[f] * (c - k)
    d1 = values[c] * (k - f)
    return d0 + d1


def _build_status_hasil(realization_percent: float | None) -> str:
    if realization_percent is None:
        return "-"
    if realization_percent <= 20:
        return "0-20%"
    if realization_percent <= 40:
        return "20-40%"
    if realization_percent <= 60:
        return "40-60%"
    if realization_percent <= 80:
        return "60-80%"
    return "80-100%"


def _safe_float(value: Any) -> float:
    try:
        number = float(value or 0)
        if not math.isfinite(number):
            return 0.0
        return number
    except (TypeError, ValueError, OverflowError):
        return 0.0


def _history_queryset(item, metric_name: str):
    return (
        MonteCarloKorporatHistory.objects
        .filter(
            corporate_risk_item=item,
            metric_name=metric_name,
        )
        .select_related("periode")
        .order_by("tanggal_data", "id")
    )


def _build_history_snapshot(histories) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for h in histories:
        rows.append({
            "periode": str(h.periode) if h.periode else "-",
            "tanggal": h.tanggal_data.isoformat() if h.tanggal_data else None,
            "value": _safe_float(h.metric_value),
            "target": _safe_float(h.target_value) if h.target_value is not None else None,
        })
    return rows


def _monthly_growth_rates(values: list[float]) -> list[float]:
    growth_rates: list[float] = []
    for i in range(1, len(values)):
        prev_val = float(values[i - 1])
        curr_val = float(values[i])

        if prev_val <= 0:
            continue

        growth = (curr_val - prev_val) / prev_val
        if math.isfinite(growth):
            growth_rates.append(growth)
    return growth_rates


def _simulate_projection(
    actual_values: list[float],
    months_ahead: int,
    n_simulations: int,
    distribution_type: str = "normal",
) -> dict[str, Any]:
    if len(actual_values) < 3:
        raise ValueError("Data histori belum cukup untuk simulasi time series bulanan.")

    growth_rates = _monthly_growth_rates(actual_values)
    if len(growth_rates) < 2:
        raise ValueError("Data histori belum cukup untuk menghitung pola pertumbuhan bulanan.")

    avg_growth = mean(growth_rates)
    std_growth = 0.0
    if len(growth_rates) > 1:
        variance = mean([(g - avg_growth) ** 2 for g in growth_rates])
        std_growth = math.sqrt(variance)

    current = float(actual_values[-1])
    monthly_results: list[list[float]] = [[] for _ in range(months_ahead)]
    actual_total = sum(actual_values)
    simulation_totals: list[float] = []

    for _ in range(n_simulations):
        simulated = current
        future_total = 0.0
        for month_idx in range(months_ahead):
            sampled_growth = _sample_growth(growth_rates, avg_growth, std_growth, distribution_type)

            # guard rail agar proyeksi tidak terlalu liar
            sampled_growth = max(min(sampled_growth, 3.0), -0.95)

            simulated = simulated * (1 + sampled_growth)
            simulated = max(simulated, 0.0)
            future_total += simulated

            monthly_results[month_idx].append(simulated)

        simulation_totals.append(actual_total + future_total)

    projection_rows: list[dict[str, float]] = []
    future_mean_total = 0.0
    p20_total = 0.0
    p40_total = 0.0
    p60_total = 0.0
    p80_total = 0.0

    for idx, values in enumerate(monthly_results):
        mean_val = mean(values) if values else 0.0
        p20 = percentile(values, 0.20)
        p40 = percentile(values, 0.40)
        p60 = percentile(values, 0.60)
        p80 = percentile(values, 0.80)

        projection_rows.append({
            "bulan_index": idx + 1,
            "mean": mean_val,
            "p20": p20,
            "p40": p40,
            "p60": p60,
            "p80": p80,
        })

        future_mean_total += mean_val
        p20_total += p20
        p40_total += p40
        p60_total += p60
        p80_total += p80

    return {
        "growth_mean": avg_growth,
        "growth_std": std_growth,
        "distribution_type": distribution_type,
        "distribution_label": _distribution_label(distribution_type),
        "projection_rows": projection_rows,
        "summary": {
            "actual_ytd_total": sum(actual_values),
            "future_mean_total": future_mean_total,
            "full_year_expected": sum(actual_values) + future_mean_total,
            "p5_total": percentile(simulation_totals, 0.05),
            "p50_total": percentile(simulation_totals, 0.50),
            "p95_total": percentile(simulation_totals, 0.95),
            "min_total": min(simulation_totals) if simulation_totals else 0.0,
            "max_total": max(simulation_totals) if simulation_totals else 0.0,
            "p20_total": p20_total,
            "p40_total": p40_total,
            "p60_total": p60_total,
            "p80_total": p80_total,
            "simulation_totals": simulation_totals,
        },
    }


def run_monte_carlo_for_korporat_item(item, forecast_periode, months_ahead: int = 9):
    config = (
        MonteCarloKorporatConfig.objects
        .select_related("corporate_risk_item")
        .get(corporate_risk_item=item, is_active=True)
    )

    histories = list(_history_queryset(item, config.metric_name))
    if len(histories) < max(3, int(config.minimum_history_points or 0)):
        raise ValueError("Data histori belum cukup untuk simulasi time series bulanan.")

    history_values = [_safe_float(h.metric_value) for h in histories]
    history_snapshot = _build_history_snapshot(histories)

    simulation_snapshot = _simulate_projection(
        actual_values=history_values,
        months_ahead=months_ahead,
        n_simulations=int(config.n_simulations or 10000),
        distribution_type=config.distribution_type or "normal",
    )

    summary = simulation_snapshot.get("summary", {})
    actual_ytd_total = _safe_float(summary.get("actual_ytd_total"))
    future_mean_total = _safe_float(summary.get("future_mean_total"))
    full_year_expected = _safe_float(summary.get("full_year_expected"))
    p20_total = _safe_float(summary.get("p20_total"))
    p40_total = _safe_float(summary.get("p40_total"))
    p60_total = _safe_float(summary.get("p60_total"))
    p80_total = _safe_float(summary.get("p80_total"))
    p50_total = _safe_float(summary.get("p50_total"))
    p95_total = _safe_float(summary.get("p95_total"))
    p5_total = _safe_float(summary.get("p5_total"))

    mean_value = future_mean_total
    p50_value = p50_total
    p80_value = p80_total
    p90_value = percentile(summary.get("simulation_totals", []), 0.90)
    min_value = _safe_float(summary.get("min_total"))
    max_value = _safe_float(summary.get("max_total"))

    target_values = [
        _safe_float(h.target_value)
        for h in histories
        if h.target_value not in (None, "")
    ]
    target_value = sum(target_values) if target_values else None

    target_analysis = _build_target_analysis(
        simulation_totals=summary.get("simulation_totals", []),
        target_value=target_value,
        actual_total=actual_ytd_total,
        average_selling_price=0,
        risk_appetite_threshold=20,
        risk_appetite_value=None,
    )
    probability_meet_target = target_analysis.get("probability_achieve_target")

    realization_percent = None
    if p80_total > 0:
        realization_percent = (actual_ytd_total / p80_total) * 100.0

    status_hasil = _build_status_hasil(realization_percent)

    # tambah label bulan agar enak dibaca di admin
    bulan_labels = [
        "Apr-26", "May-26", "Jun-26", "Jul-26", "Aug-26", "Sep-26",
        "Oct-26", "Nov-26", "Dec-26", "Jan-27", "Feb-27", "Mar-27",
    ]
    for idx, row in enumerate(simulation_snapshot["projection_rows"]):
        if idx < len(bulan_labels):
            row["bulan"] = bulan_labels[idx]
        else:
            row["bulan"] = f"Month-{idx+1}"

    simulation_snapshot["summary"].update({
        "actual_ytd_total": actual_ytd_total,
        "future_mean_total": future_mean_total,
        "full_year_expected": full_year_expected,
        "p20_total": p20_total,
        "p40_total": p40_total,
        "p60_total": p60_total,
        "p80_total": p80_total,
        "p95_total": p95_total,
        "target_analysis": target_analysis,
        "realization_percent": realization_percent or 0.0,
        "distribution_type": config.distribution_type or "normal",
        "distribution_label": _distribution_label(config.distribution_type or "normal"),
    })

    # =========================
    # KUNCI AGAR TIDAK DOBEL
    # =========================
    result = _replace_result(
        MonteCarloKorporatResult,
        {
            "corporate_risk_item": item,
            "forecast_periode": forecast_periode,
            "metric_name": config.metric_name,
        },
        {
            "mean_value": _decimal_18(mean_value),
            "p50_value": _decimal_18(p50_value),
            "p80_value": _decimal_18(p80_value),
            "p90_value": _decimal_18(p90_value),
            "min_value": _decimal_18(min_value),
            "max_value": _decimal_18(max_value),
            "probability_meet_target": _decimal_probability(probability_meet_target),
            "target_value": _decimal_18(target_value),
            "forecast_total": _decimal(target_analysis.get("forecast_total")),
            "target_gap": _decimal(target_analysis.get("target_gap")) or Decimal("0"),
            "average_selling_price": _decimal(target_analysis.get("average_selling_price")) or Decimal("0"),
            "potential_loss": _decimal(target_analysis.get("potential_loss")) or Decimal("0"),
            "probability_achieve_target": _decimal_probability(target_analysis.get("probability_achieve_target")),
            "probability_not_achieve_target": _decimal_probability(target_analysis.get("probability_not_achieve_target")),
            "target_status": target_analysis.get("target_status", ""),
            "risk_status": target_analysis.get("risk_status", ""),
            "worst_case_value": _decimal(target_analysis.get("worst_case_value")) or _decimal(p5_total),
            "baseline_value": _decimal(target_analysis.get("baseline_value")) or _decimal(p50_total),
            "best_case_value": _decimal(target_analysis.get("best_case_value")) or _decimal(p95_total),
            "var_95": _decimal(target_analysis.get("var_95")) or Decimal("0"),
            "requires_mitigation": bool(target_analysis.get("requires_mitigation", False)),
            "status_hasil": status_hasil,
            "history_snapshot": history_snapshot,
            "simulation_snapshot": simulation_snapshot,
        },
    )

    # optional: kalau result diupdate, insight lama untuk result ini dibersihkan
    AIInsightKorporat.objects.filter(monte_carlo_result=result).delete()

    return result


def generate_rule_based_ai_insight_for_result(result):
    summary = (result.simulation_snapshot or {}).get("summary", {})
    projection_rows = (result.simulation_snapshot or {}).get("projection_rows", [])
    metric_name = result.metric_name or "metric risiko"
    metric_lower = metric_name.lower()

    actual_ytd = float(summary.get("actual_ytd_total") or 0)
    p80_total = float(summary.get("p80_total") or 0)
    full_year_expected = float(summary.get("full_year_expected") or 0)
    future_mean_total = float(summary.get("future_mean_total") or 0)

    realization_percent = 0.0
    if p80_total > 0:
        realization_percent = (actual_ytd / p80_total) * 100

    if realization_percent <= 20:
        tingkat = "rendah"
        kemungkinan = "20%"
    elif realization_percent <= 40:
        tingkat = "moderat"
        kemungkinan = "40%"
    elif realization_percent <= 60:
        tingkat = "cukup tinggi"
        kemungkinan = "60%"
    elif realization_percent <= 80:
        tingkat = "tinggi"
        kemungkinan = "80%"
    else:
        tingkat = "sangat tinggi"
        kemungkinan = "100%"

    tren = "fluktuatif"
    if projection_rows:
        first_mean = float(projection_rows[0].get("mean") or 0)
        last_mean = float(projection_rows[-1].get("mean") or 0)
        if last_mean > first_mean * 1.1:
            tren = "meningkat"
        elif last_mean < first_mean * 0.9:
            tren = "menurun"
    else:
        tren = "relatif stabil"

    if "piutang" in metric_lower:
        risk_label = "risiko saldo piutang"
        driver_1 = "Volatilitas historis saldo piutang dan pola pembayaran pelanggan."
        driver_3 = "Adanya potensi peningkatan outstanding atau keterlambatan pembayaran pada periode proyeksi."
        driver_4 = "Risiko utama adalah tekanan terhadap arus kas, aging piutang, dan potensi penurunan kolektibilitas."
        actions = (
            "1. Percepat penagihan dan monitoring aging piutang secara berkala.\n"
            "2. Prioritaskan penyelesaian pelanggan/saldo dengan risiko keterlambatan terbesar.\n"
            "3. Koordinasikan rencana penurunan outstanding dengan unit komersial dan keuangan.\n"
            "4. Tetapkan trigger eskalasi untuk saldo piutang yang melewati risk appetite.\n"
            "5. Evaluasi efektivitas kebijakan pembayaran, reminder, dan mekanisme penagihan."
        )
    elif "cyber" in metric_lower or "siber" in metric_lower or "incident" in metric_lower:
        risk_label = "risiko siber"
        driver_1 = "Volatilitas historis incident cyber yang tinggi."
        driver_3 = "Adanya potensi lonjakan ancaman pada periode proyeksi."
        driver_4 = (
            "Risiko utama bukan hanya jumlah threat, tetapi kemungkinan eskalasi "
            "menjadi insiden yang mengganggu atau merusak sistem."
        )
        actions = (
            "1. Perkuat monitoring dan early warning untuk aset IT/OT kritikal.\n"
            "2. Tingkatkan kesiapan incident response dan containment playbook.\n"
            "3. Prioritaskan hardening, patching, dan segmentasi jaringan pada sistem kritikal.\n"
            "4. Lakukan evaluasi berkala atas kontrol mitigasi agar threat tidak berkembang "
            "menjadi gangguan operasional.\n"
            "5. Fokuskan pengendalian pada zero tolerance terhadap insiden yang merusak sistem."
        )
    else:
        risk_label = f"risiko pada metric {metric_name}"
        driver_1 = f"Volatilitas historis {metric_name}."
        driver_3 = "Adanya potensi perubahan nilai pada periode proyeksi."
        driver_4 = "Risiko utama adalah deviasi terhadap target, threshold, atau risk appetite yang ditetapkan."
        actions = (
            "1. Monitor realisasi dan deviasi terhadap target secara berkala.\n"
            "2. Identifikasi driver utama yang memengaruhi perubahan proyeksi.\n"
            "3. Tetapkan trigger eskalasi saat proyeksi melewati risk appetite.\n"
            "4. Evaluasi efektivitas kontrol dan rencana mitigasi berjalan.\n"
            "5. Perbarui data historis agar simulasi mencerminkan kondisi terbaru."
        )

    executive_summary = (
        f"Berdasarkan hasil simulasi Monte Carlo untuk metric '{metric_name}', {risk_label} pada item "
        f"'{result.corporate_risk_item}' menunjukkan profil eksposur {tingkat} "
        f"dengan tingkat kemungkinan indikatif {kemungkinan}. "
        f"Proyeksi hingga akhir periode memperlihatkan pola {tren}, dengan "
        f"full year expected sebesar {full_year_expected:,.3f} dan "
        f"skenario konservatif P80 sebesar {p80_total:,.3f}. "
        f"Realisasi year-to-date saat ini masih berada pada {realization_percent:,.2f}% "
        f"dari skenario konservatif."
    )

    key_drivers = (
        f"1. {driver_1}\n"
        f"2. Proyeksi mean sisa periode sebesar {future_mean_total:,.3f}.\n"
        f"3. {driver_3}\n"
        f"4. {driver_4}"
    )

    insight, _ = AIInsightKorporat.objects.update_or_create(
        corporate_risk_item=result.corporate_risk_item,
        monte_carlo_result=result,
        defaults={
            "executive_summary": executive_summary,
            "key_drivers": key_drivers,
            "recommended_actions": actions,
        },
    )
    return insight

def map_risk_appetite(probability_percent):
    """
    Custom mapping sesuai selera risiko PLN Batam
    """

    if probability_percent <= 20:
        return 20
    elif probability_percent <= 40:
        return 40
    elif probability_percent <= 80:
        return 40   # ← ini yang kamu mau (80% dianggap 40%)
    else:
        return 60
    

def _normalize_ai_user_context(value, max_length=5000):
    # V4.11.11 — preserve AI user context line breaks.
    value = str(value or "").replace("\r\n", "\n").replace("\r", "\n")

    normalized_lines = []
    for line in value.split("\n"):
        line = re.sub(r"[ \t]+", " ", line).strip()
        normalized_lines.append(line)

    normalized = "\n".join(normalized_lines)
    normalized = re.sub(r"\n{3,}", "\n\n", normalized).strip()

    if len(normalized) > max_length:
        normalized = normalized[:max_length].rstrip()

    return normalized


# V4.11.13 — context-aware AI synthesis + context-aware fallback.

_AI_CONTEXT_STOPWORDS = {
    "yang", "dan", "atau", "untuk", "dengan", "dari", "pada", "dalam",
    "risiko", "risk", "realisasi", "nilai", "target", "metric", "metrik",
    "periode", "forecast", "status", "utama", "user", "bisnis",
}


def _ai_context_keywords(text):
    tokens = re.findall(r"[a-z0-9]+", str(text or "").lower())
    return {
        token for token in tokens
        if len(token) >= 4 and token not in _AI_CONTEXT_STOPWORDS
    }


def _ai_context_clean_line(line):
    line = str(line or "").strip().strip('"').strip("'").strip()
    return re.sub(r"[ \\t]+", " ", line).strip()


def _ai_context_sections(user_context):
    sections = []
    current_heading = "KONTEKS BISNIS"
    heading_markers = (
        "RISK DRIVER", "ANALISA", "ANALISIS", "PROGRAM", "PERLAKUAN",
        "MANAGEMENT DECISION", "MANAGEMENT ACTION", "ARAHAN", "KEPUTUSAN",
        "MITIGASI",
    )

    for raw in str(user_context or "").splitlines():
        line = _ai_context_clean_line(raw)
        if not line:
            continue
        upper = line.upper()
        looks_heading = (
            len(line) <= 120
            and (
                any(marker in upper for marker in heading_markers)
                or (upper == line and len(line.split()) <= 10)
            )
        )
        if looks_heading:
            current_heading = line
            continue
        sections.append((current_heading, line))
    return sections


def _classify_ai_user_context(result, user_context):
    risk_item = result.corporate_risk_item
    risk_title = getattr(risk_item, "peristiwa_risiko", None) or str(risk_item)
    metrics = (result.metric_snapshot or {}).get("metrics", [])
    metric_names = [
        str(row.get("metric_name") or "").strip()
        for row in metrics
        if str(row.get("metric_name") or "").strip()
    ]

    reference_tokens = _ai_context_keywords(" ".join([risk_title] + metric_names))
    strong_tokens = set()
    for name in metric_names:
        strong_tokens.update(_ai_context_keywords(name))
    strong_tokens -= {"biaya", "volume", "harga", "jumlah", "total", "energi"}

    direct, cross = [], []
    for heading, line in _ai_context_sections(user_context):
        tokens = _ai_context_keywords(line)
        overlap = tokens & reference_tokens
        is_direct = bool(tokens & strong_tokens) or len(overlap) >= 2
        item = {"heading": heading, "line": line, "overlap": sorted(overlap)}
        (direct if is_direct else cross).append(item)

    return {
        "risk_title": risk_title,
        "metric_names": metric_names,
        "direct": direct,
        "cross": cross,
    }


def _compact_context_lines(items, limit=4):
    lines, seen = [], set()
    for item in items:
        text = _ai_context_clean_line(item.get("line"))
        key = text.lower()
        if not text or key in seen:
            continue
        seen.add(key)
        lines.append(text)
        if len(lines) >= limit:
            break
    return lines


def _context_aware_rule_based_fallback(
    result,
    executive_summary,
    key_findings,
    recommended_actions,
    user_context,
):
    classified = _classify_ai_user_context(result, user_context)
    direct_lines = _compact_context_lines(classified["direct"], limit=4)
    cross_lines = _compact_context_lines(classified["cross"], limit=4)
    metric_names = classified["metric_names"]
    risk_title = classified["risk_title"]

    if direct_lines:
        executive_summary = (
            f"{executive_summary} "
            "Konteks bisnis user yang memiliki keterkaitan langsung digunakan sebagai "
            "informasi pendukung dan tidak mengubah angka hasil simulasi."
        )
    elif cross_lines:
        executive_summary = (
            f"{executive_summary} "
            "Konteks bisnis user yang tersedia belum memiliki keterkaitan langsung yang "
            f"cukup dengan {risk_title}; konteks tersebut diperlakukan sebagai "
            "cross-risk/supporting context dan tidak mengubah hasil simulasi."
        )

    context_findings = []
    if direct_lines:
        context_findings.append("Konteks bisnis user yang relevan langsung:")
        context_findings.extend(f"- {line}" for line in direct_lines)
    if cross_lines:
        context_findings.append(
            "Cross-risk/supporting context dari user (tidak diperlakukan sebagai driver langsung):"
        )
        context_findings.extend(f"- {line}" for line in cross_lines)
    if context_findings:
        key_findings = f"{key_findings.rstrip()}\n\n" + "\n".join(context_findings)

    actions = []
    direct_action_items = [
        item for item in classified["direct"]
        if any(
            marker in str(item.get("heading") or "").upper()
            for marker in (
                "MANAGEMENT DECISION", "MANAGEMENT ACTION", "ARAHAN", "KEPUTUSAN",
                "PROGRAM", "PERLAKUAN", "MITIGASI",
            )
        )
    ]
    for line in _compact_context_lines(direct_action_items, limit=3):
        actions.append(f"Tindak lanjuti arahan/program user yang relevan: {line}")

    metric_label = ", ".join(metric_names) if metric_names else "metric risiko terkait"
    actions.append(
        f"Monitor {metric_label} secara bulanan dan bandingkan aktual dengan forecast P50 serta target RKAP."
    )

    p50 = float(getattr(result, "forecast_total", 0) or 0)
    target = float(getattr(result, "target_value", 0) or 0)
    p_not = float(getattr(result, "probability_not_achieve_target", 0) or 0)
    actions.append(
        f"Gunakan gap forecast P50 ({p50:,.2f}) terhadap target ({target:,.2f}) "
        f"dan probabilitas tidak tercapai ({p_not:,.2f}%) sebagai trigger eskalasi manajemen."
    )
    if cross_lines:
        actions.append(
            "Validasi keterkaitan cross-risk/supporting context user dengan risiko ini "
            "sebelum menjadikannya driver atau mitigasi langsung."
        )

    recommended_actions = "\n".join(
        f"{idx}. {text}" for idx, text in enumerate(actions[:5], start=1)
    )

    logger.warning(
        "AI Insight CONTEXT-AWARE FALLBACK result=%s direct_context=%s cross_context=%s",
        getattr(result, "pk", "-"), len(direct_lines), len(cross_lines),
    )
    return executive_summary, key_findings, recommended_actions


def _polish_multi_metric_insight_context_aware(
    result,
    executive_summary,
    key_findings,
    recommended_actions,
    user_context="",
):
    """One context-aware AI call; deterministic context-aware fallback on failure."""
    user_context = _normalize_ai_user_context(user_context, max_length=5000)

    if not user_context:
        return _polish_multi_metric_insight_with_ai(
            result, executive_summary, key_findings, recommended_actions,
        )

    setting = AppSetting.get_solo()
    risk_item = result.corporate_risk_item
    risk_number = getattr(risk_item, "no_item", None)
    risk_title = getattr(risk_item, "peristiwa_risiko", None) or str(risk_item)
    metrics = (result.metric_snapshot or {}).get("metrics", [])
    metric_names = [
        str(row.get("metric_name") or "").strip()
        for row in metrics if str(row.get("metric_name") or "").strip()
    ]
    direction_rows = []
    for row in metrics:
        name = str(row.get("metric_name") or "-").strip()
        direction = str(row.get("direction") or "").strip()
        if direction:
            direction_rows.append(f"{name}: {direction}")

    classified = _classify_ai_user_context(result, user_context)
    direct_preview = _compact_context_lines(classified["direct"], limit=8)
    cross_preview = _compact_context_lines(classified["cross"], limit=8)

    system_facts = (
        f"Risk #: {risk_number or '-'}\n"
        f"Peristiwa risiko: {risk_title}\n"
        f"Periode forecast: {result.forecast_periode}\n"
        f"Status target: {result.target_status or '-'}\n"
        f"Status risiko: {result.risk_status or '-'}\n"
        f"Target RKAP: {float(result.target_value or 0):,.4f}\n"
        f"Forecast P50: {float(result.forecast_total or 0):,.4f}\n"
        f"Gap target: {float(result.target_gap or 0):,.4f}\n"
        f"Probabilitas target tercapai: {float(result.probability_achieve_target or 0):,.2f}%\n"
        f"Probabilitas target tidak tercapai: {float(result.probability_not_achieve_target or 0):,.2f}%\n"
        f"VaR 95%: {float(result.var_95 or 0):,.4f}\n"
        f"Metric: {', '.join(metric_names) or '-'}\n"
        f"Direction: {', '.join(direction_rows) or '-'}"
    )

    direct_hint = "\n".join("- " + x for x in direct_preview) or "- Tidak ada kandidat direct yang kuat."
    cross_hint = "\n".join("- " + x for x in cross_preview) or "- Tidak ada."

    prompt = f"""
Anda adalah konsultan Enterprise Risk Management untuk Direksi PLN Batam.

TUJUAN
Gabungkan fakta hasil Monte Carlo dengan Konteks Bisnis & Arahan Analisis dari user
menjadi insight manajemen yang spesifik, singkat, dan dapat ditindaklanjuti.

HIERARKI SUMBER
1. SYSTEM / MONTE CARLO FACTS authoritative dan tidak boleh diubah.
2. USER BUSINESS CONTEXT adalah supporting context.
3. Bila user context bertentangan dengan fakta sistem, pertahankan fakta sistem.
4. Jangan mengubah target, direction/polarity, P5/P50/P95, probability, VaR,
   validation status, atau hasil Monte Carlo.

RELEVANSI
- Hanya gunakan konteks user yang material terhadap Risk #{risk_number or '-'}: {risk_title}.
- Metric risiko: {', '.join(metric_names) or '-'}.
- Jangan memaksa konteks tidak relevan menjadi driver risiko.
- Konteks tidak langsung harus disebut cross-risk/supporting context.
- Arahan/program user menjadi recommended action hanya bila relevan langsung.

SYSTEM / MONTE CARLO FACTS
{system_facts}

RULE-BASED BASELINE
Executive Summary:
{executive_summary}

Key Findings:
{key_findings}

Recommended Actions:
{recommended_actions}

USER BUSINESS CONTEXT — RAW
{user_context}

PRE-CLASSIFICATION HINT
Direct candidates:
{direct_hint}

Cross-risk/supporting candidates:
{cross_hint}

OUTPUT
Kembalikan JSON valid saja dengan key executive_summary, key_findings, recommended_actions.
- executive_summary: 1-2 paragraf pendek; mulai dari implikasi manajemen utama.
- key_findings: 3-5 poin/baris; gabungkan sinyal Monte Carlo dan konteks user relevan.
- recommended_actions: 3-5 aksi spesifik; gunakan program/management action user yang relevan.
- Jangan gunakan daftar generik tanpa menjelaskan aksi spesifik.
"""

    provider = (setting.ai_provider or "").strip().lower()
    if (
        not setting.ai_aktif
        or not setting.runtime_ai_api_key
        or provider not in {AppSetting.AI_PROVIDER_GEMINI, AppSetting.AI_PROVIDER_OPENAI}
    ):
        return _context_aware_rule_based_fallback(
            result, executive_summary, key_findings, recommended_actions, user_context,
        )

    try:
        data = _generate_management_language(setting, prompt)
    except Exception as exc:
        logger.exception(
            "External AI context-aware polish failed provider=%s model=%s result=%s: %s",
            provider, setting.ai_model, getattr(result, "pk", "-"), exc,
        )
        return _context_aware_rule_based_fallback(
            result, executive_summary, key_findings, recommended_actions, user_context,
        )

    if not data:
        logger.warning(
            "External AI context-aware polish returned empty response provider=%s model=%s result=%s",
            provider, setting.ai_model, getattr(result, "pk", "-"),
        )
        return _context_aware_rule_based_fallback(
            result, executive_summary, key_findings, recommended_actions, user_context,
        )

    polished = (
        _coerce_ai_text(data.get("executive_summary"), executive_summary),
        _coerce_ai_text(data.get("key_findings"), key_findings),
        _coerce_ai_text(data.get("recommended_actions"), recommended_actions),
    )
    logger.info(
        "AI Insight CONTEXT-AWARE SUCCESS provider=%s model=%s result=%s direct_candidates=%s cross_candidates=%s",
        provider, setting.ai_model, getattr(result, "pk", "-"),
        len(direct_preview), len(cross_preview),
    )
    return polished


def generate_rule_based_ai_insight_for_multi_metric_result(result, user_context=""):
    """
    V4.11 — one AI insight call; management decision is derived from the same insight.

    user_context is business context only. It must not replace or override
    target, polarity, percentile, probability, validation, or other system
    facts from the Monte Carlo result.
    """
    metrics = (result.metric_snapshot or {}).get("metrics", [])
    snapshot = result.simulation_snapshot or {}
    projection_rows = snapshot.get("projection_rows", [])
    target_analysis = snapshot.get("target_analysis") or {}
    user_context = _normalize_ai_user_context(user_context, max_length=5000)

    if not metrics:
        raise ValueError("Metric snapshot belum tersedia.")

    top_metric = max(
        metrics,
        key=lambda x: float(x.get("mean_score") or 0)
    )

    weak_metrics = [
        m.get("metric_name", "-")
        for m in metrics
        if float(m.get("mean_score") or 0) <= 20
    ]

    trend = "relatif stabil"
    if projection_rows:
        first_score = float(projection_rows[0].get("mean_score") or 0)
        last_score = float(projection_rows[-1].get("mean_score") or 0)

        if last_score > first_score + 5:
            trend = "meningkat"
        elif last_score < first_score - 5:
            trend = "menurun"

    risk_item = result.corporate_risk_item
    risk_number = getattr(risk_item, "no_item", None)
    risk_title = getattr(risk_item, "peristiwa_risiko", None) or str(risk_item)
    risk_label = f"Risiko {risk_number} - {risk_title}" if risk_number else risk_title

    executive_summary = (
        f"Berdasarkan hasil simulasi multi-metric Monte Carlo, {risk_label} "
        f"untuk periode forecast {result.forecast_periode} berada pada level {result.status_hasil} "
        f"dengan Composite Risk Score sebesar {float(result.composite_score):,.2f} "
        f"dan skenario konservatif P80 sebesar {float(result.p80_score):,.2f}. "
        f"Tren proyeksi bulanan menunjukkan pola {trend}."
    )
    if target_analysis:
        mitigation_text = (
            "perlu mitigasi"
            if result.requires_mitigation
            else "cukup dimonitor dengan trigger bulanan"
        )
        executive_summary = (
            f"{risk_label} untuk periode forecast {result.forecast_periode} memiliki status target "
            f"{result.target_status or '-'} dan status risiko {result.risk_status or '-'}. "
            f"Forecast total berbasis median/P50 sebesar {float(result.forecast_total or 0):,.0f}, "
            f"dibandingkan target RKAP {float(result.target_value or 0):,.0f}. "
            f"Gap terhadap target sebesar {float(result.target_gap or 0):,.0f} dengan estimasi "
            f"potential loss {float(result.potential_loss or 0):,.0f}. "
            f"Probabilitas target tercapai {float(result.probability_achieve_target or 0):,.2f}% "
            f"dan probabilitas target tidak tercapai {float(result.probability_not_achieve_target or 0):,.2f}%. "
            f"VaR 95% tercatat sebesar {float(result.var_95 or 0):,.0f}. "
            f"Berdasarkan risk appetite, risiko ini {mitigation_text}."
        )

    key_findings = (
        f"Driver utama risiko adalah {top_metric.get('metric_name', '-')} "
        f"dengan score {float(top_metric.get('mean_score') or 0):,.2f}. "
        f"Hal ini menunjukkan bahwa profil risiko sangat dipengaruhi oleh metric tersebut."
    )

    if weak_metrics:
        key_findings += (
            f"\nMetric yang perlu perhatian khusus adalah: {', '.join(weak_metrics)} "
            f"karena memiliki score rendah terhadap target/threshold."
        )
    if target_analysis:
        key_findings += (
            f"\nForecast total berbasis median/P50 sebesar {float(result.forecast_total or 0):,.2f}, "
            f"target RKAP {float(result.target_value or 0):,.2f}, gap {float(result.target_gap or 0):,.2f}, "
            f"potential loss {float(result.potential_loss or 0):,.2f}, dan VaR 95% {float(result.var_95 or 0):,.2f}."
        )

    recommended_actions = (
        "1. Prioritaskan mitigasi pada metric dengan kontribusi risiko terbesar.\n"
        "2. Review threshold dan target pada metric dengan score rendah.\n"
        "3. Lakukan monitoring bulanan terhadap tren aktual dan proyeksi.\n"
        "4. Bandingkan hasil simulasi dengan risk appetite perusahaan.\n"
        "5. Gunakan skenario P80 sebagai dasar kewaspadaan manajemen."
    )
    if target_analysis and result.requires_mitigation:
        recommended_actions += (
            "\n6. Karena probabilitas target tidak tercapai atau potential loss melewati risk appetite, "
            "siapkan rencana mitigasi demand/penjualan dan trigger eskalasi bulanan."
        )

    executive_summary, key_findings, recommended_actions = _polish_multi_metric_insight_context_aware(
        result,
        executive_summary,
        key_findings,
        recommended_actions,
        user_context=user_context,
    )

    # V4.11.10 — Executive Decision Summary
    # Draft Management Decision diringkas secara deterministik dari hasil AI Insight
    # yang sama: Executive Summary + Key Findings + Recommended Actions.
    # Tidak ada AI call kedua.
    def _decision_clean(value):
        value = str(value or "")
        value = re.sub(r"\*\*|__|`", "", value)
        value = re.sub(r"(?m)^\s*[-•]\s*", "", value)
        value = re.sub(
            r"(?mi)^\s*(Executive Summary|Key Findings|Recommended Actions)\s*:?\s*",
            "",
            value,
        )
        value = re.sub(
            r"(?i)\b(Aksi Jangka Pendek|Aksi Jangka Menengah|Aksi Jangka Panjang)"
            r"\s*(?:\([^)]*\))?\s*:?\s*",
            "",
            value,
        )
        value = re.sub(
            r"(?i)\b(30 Hari|60 Hari|90 Hari(?:\s*&\s*Berkelanjutan)?)\s*:?\s*",
            "",
            value,
        )
        value = re.sub(
            r"^(Direksi\s+(?:yang\s+terhormat|Yth\.?)\s*,?\s*)",
            "",
            value,
            flags=re.I,
        )
        value = re.sub(r"\s+", " ", value).strip()
        return value

    def _decision_sentences(value):
        value = _decision_clean(value)
        if not value:
            return []
        parts = re.split(r"(?<=[.!?])\s+", value)
        return [
            part.strip()
            for part in parts
            if len(part.strip()) >= 18
        ]

    def _decision_pick(value):
        sentences = _decision_sentences(value)
        return sentences[0] if sentences else ""

    def _decision_compact(value, limit=145):
        value = _decision_clean(value)
        if not value:
            return ""
        if len(value) <= limit:
            return value
        shortened = value[:limit].rsplit(" ", 1)[0].rstrip(" ,;:-")
        return shortened + "."

    summary_part = _decision_compact(
        _decision_pick(executive_summary),
        145,
    )
    finding_part = _decision_compact(
        _decision_pick(key_findings),
        135,
    )
    action_part = _decision_compact(
        _decision_pick(recommended_actions),
        145,
    )

    parts = []
    for candidate in (summary_part, finding_part, action_part):
        if not candidate:
            continue

        candidate_norm = re.sub(
            r"[^a-z0-9]+",
            " ",
            candidate.lower(),
        ).strip()

        is_duplicate = False
        for existing in parts:
            existing_norm = re.sub(
                r"[^a-z0-9]+",
                " ",
                existing.lower(),
            ).strip()
            a = set(candidate_norm.split())
            b = set(existing_norm.split())
            if a and b and len(a & b) / len(a | b) >= 0.72:
                is_duplicate = True
                break

        if not is_duplicate:
            parts.append(candidate)

    management_decision_draft = " ".join(parts[:3]).strip()

    # Hard ceiling agar tetap 2–3 baris pada Executive Dashboard.
    if len(management_decision_draft) > 430:
        management_decision_draft = (
            management_decision_draft[:430]
            .rsplit(" ", 1)[0]
            .rstrip(" ,;:-")
            + "."
        )

    if not management_decision_draft:
        management_decision_draft = (
            "Prioritaskan tindak lanjut atas temuan utama AI Insight dan lakukan "
            "monitoring berkala; eskalasikan kepada manajemen apabila kondisi tidak membaik."
        )

    insight, _ = MultiMetricAIInsightKorporat.objects.update_or_create(
        multi_metric_result=result,
        defaults={
            "executive_summary": executive_summary,
            "key_findings": key_findings,
            "recommended_actions": recommended_actions,
            "user_context": user_context,
            "management_decision_draft": management_decision_draft,
        },
    )

    return insight


# HJR_RATIO_OF_TOTALS_V1
"""HJR ratio-of-totals. No changes to COP/SUM or process-global RNG."""

def _is_hjr_ratio_metric(metric):
    return (metric is not None
            and getattr(metric, 'aggregation_type', '') == 'ratio'
            and str(getattr(metric, 'unit', '')).replace(' ', '').casefold() == 'rp/kwh')


def _hjr_ratio_inputs(metric, period):
    from types import SimpleNamespace
    from calendar import monthrange
    from datetime import date
    numerator = metric.ratio_numerator_metric
    denominator = metric.ratio_denominator_metric
    if numerator is None or denominator is None or numerator.pk == denominator.pk:
        raise ValueError('HJR membutuhkan pembilang dan penyebut yang berbeda.')
    if numerator.aggregation_type != 'sum' or denominator.aggregation_type != 'sum':
        raise ValueError('HJR membutuhkan sumber SUM bulanan; sumber kumulatif perlu adapter tersendiri.')
    if str(numerator.unit).strip().casefold() not in {'rp', 'idr'} or str(denominator.unit).strip().casefold() != 'kwh':
        raise ValueError('HJR membutuhkan satuan sumber Rp dan kWh mentah.')
    cutoff = period.tanggal_selesai
    maps = []
    for source in (numerator, denominator):
        table = {}
        for row in MonteCarloMetricHistory.objects.filter(metric=source, tanggal_data__lte=cutoff).exclude(status=MonteCarloMetricHistory.STATUS_UNUPDATED).select_related('periode').order_by('tanggal_data', 'pk'):
            key = (row.tanggal_data.year, row.tanggal_data.month)
            if key in table:
                raise ValueError(f'HJR: duplikat bulan {key} pada metrik {source.pk}.')
            value = float(row.metric_value) if row.metric_value is not None else float('nan')
            if not math.isfinite(value) or value < 0 or (source.pk == denominator.pk and value <= 0):
                raise ValueError(f'HJR: nilai sumber tidak valid pada metrik {source.pk}, bulan {key}.')
            table[key] = (value, row.periode)
        maps.append(table)
    required = {(cutoff.year, m) for m in range(1, cutoff.month + 1)}
    if any(not required.issubset(table) for table in maps):
        raise ValueError('HJR: sumber Januari sampai periode laporan belum lengkap.')
    keys = sorted(set(maps[0]) & set(maps[1]))
    if len(keys) < 3 or keys[-1] != (cutoff.year, cutoff.month):
        raise ValueError('HJR: histori berpasangan minimal tiga bulan dan harus mencakup bulan laporan.')
    nums = [maps[0][k][0] for k in keys]
    dens = [maps[1][k][0] for k in keys]
    histories = [SimpleNamespace(tanggal_data=date(y, m, monthrange(y, m)[1]),
        metric_value=maps[0][(y,m)][0] / maps[1][(y,m)][0], periode=maps[0][(y,m)][1]) for y,m in keys]
    data = dict(numerator_values=nums, denominator_values=dens,
        actual_numerator=sum(maps[0][k][0] for k in required),
        actual_denominator=sum(maps[1][k][0] for k in required),
        numerator_metric_id=numerator.pk, denominator_metric_id=denominator.pk,
        cutoff=cutoff.isoformat(), months_ahead=12-cutoff.month)
    return histories, data


def _simulate_hjr_ratio(data, n_simulations=10000, rng_seed=None, distribution_type="lognormal"):
    # Explicit ratio model, respecting Normal/Lognormal selection. SMA3/P15
    # supplies arithmetic means/sigmas. Independence is an assumption, not observed correlation.
    nums = [float(x) for x in data['numerator_values']]
    dens = [float(x) for x in data['denominator_values']]
    n = int(n_simulations)
    horizon = int(data['months_ahead'])
    an, ad = float(data['actual_numerator']), float(data['actual_denominator'])
    if n < 1000 or not 0 <= horizon <= 12 or len(nums) != len(dens) or len(nums) < 3:
        raise ValueError('HJR: jumlah trials, horizon atau pasangan histori tidak valid.')
    if any(not math.isfinite(v) or v < 0 for v in nums) or any(not math.isfinite(v) or v <= 0 for v in dens):
        raise ValueError('HJR: histori pembilang/penyebut tidak valid.')
    if not math.isfinite(an) or an < 0 or not math.isfinite(ad) or ad <= 0:
        raise ValueError('HJR: aktual pembilang/penyebut tidak valid.')
    seed = 20261022 if rng_seed is None else int(rng_seed)
    rng = random.Random(seed)
    model = str(distribution_type).casefold()
    if model not in {'normal', 'lognormal'}:
        raise ValueError('HJR ratio mendukung Normal/Lognormal; model lain perlu kajian.')
    def sample(mu, sigma):
        if model == 'normal':
            return max(rng.gauss(mu, sigma), 0.)
        if mu <= 0:
            raise ValueError('HJR Lognormal memerlukan mean positif.')
        variance_log = math.log1p((sigma/mu)**2)
        return rng.lognormvariate(math.log(mu)-variance_log/2, math.sqrt(variance_log))
    def path(values):
        sigma = max(abs(mean(values[-3:]) - _percentile(values, .15)), .0001)
        rolling = list(values)
        future = []
        for _ in range(horizon):
            mu = mean(rolling[-3:]); future.append(mu); rolling.append(mu)
        return future, sigma
    np, ns = path(nums); dp, ds = path(dens)
    totals, monthly = [], [[] for _ in range(horizon)]
    for _ in range(n):
        tn, td = an, ad
        for i, (nm, dm) in enumerate(zip(np, dp)):
            sn, sd = sample(nm, ns), sample(dm, ds)
            if sd <= 0:
                raise ValueError('HJR: sampel kWh nol; model ketidakpastian perlu dikaji, hasil tidak disimpan.')
            tn += sn; td += sd; monthly[i].append(sn/sd)
        totals.append(tn/td)
    projections = []
    for i, draws in enumerate(monthly):
        row = dict(bulan_index=i+1, mean=np[i]/dp[i], p50=_percentile(draws,.5),
            p15=_percentile(draws,.15), stdev_f=_stdev(draws), source='hjr_ratio_of_monthly_draws')
        row.update({f'p{p}':_percentile(draws,p/100) for p in (20,40,60,80)})
        projections.append(row)
    actual = an/ad
    expected = (an+sum(np))/(ad+sum(dp))
    ratios = [a/b for a,b in zip(nums,dens)]
    stats = dict(mean=mean(ratios), std=_stdev(ratios), min=min(ratios), max=max(ratios),
        skewness=_skewness(ratios), sma_window=3, f_p50=np[0]/dp[0] if horizon else actual,
        f_p15=_percentile(ratios,.15), std_dev=_stdev(ratios),
        aggregation_method='ratio_of_totals', actual_semantics='YTD_revenue_divided_by_YTD_kWh',
        forecast_semantics='full_year_revenue_divided_by_full_year_kWh',
        patch='HJR_RATIO_OF_TOTALS_V1', rng_seed=seed, simulation_distribution_type=model,
        dependency_model='independent_numerator_denominator_innovations',
        uncertainty_method='SMA3_P15_sigma_arithmetic_moment_matched_'+model,
        source_numerator_metric_id=data['numerator_metric_id'], source_denominator_metric_id=data['denominator_metric_id'],
        actual_numerator=an, actual_denominator=ad, cutoff=data['cutoff'])
    result = dict(actual_total=actual, future_mean_total=sum(np)/sum(dp) if horizon else 0.,
        full_year_expected=expected, min_total=min(totals), max_total=max(totals),
        distribution_type=model, distribution_label=model.title()+' (rasio dua sumber)',
        projection_rows=projections, simulation_totals=totals, descriptive_stats=stats)
    result.update({f'p{p}_total':_percentile(totals,p/100) for p in (5,20,40,50,60,80,90,95)})
    return result
