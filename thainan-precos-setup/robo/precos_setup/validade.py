from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/Sao_Paulo")
VALIDADE = timedelta(hours=30)
FOLGA_FUTURO = timedelta(minutes=10)


def agora():
    return datetime.now(TZ)


def ler_data(valor):
    try:
        data = datetime.fromisoformat(valor)
        return data if data.utcoffset() is not None else None
    except (TypeError, ValueError):
        return None


def iso(data):
    return data.astimezone(TZ).isoformat(timespec="seconds")


def valida(data, referencia):
    if not isinstance(data, datetime):
        data = ler_data(data)
    return data is not None and data.utcoffset() is not None and -FOLGA_FUTURO <= referencia - data <= VALIDADE
