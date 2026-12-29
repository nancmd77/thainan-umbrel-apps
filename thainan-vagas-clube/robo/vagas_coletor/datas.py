"""Relógio do coletor e fuso das consultas e da agenda."""

from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

try:
    SAO_PAULO = ZoneInfo("America/Sao_Paulo")
except ZoneInfoNotFoundError:
    # Windows sem base IANA: São Paulo usa UTC−03:00 sem horário de verão desde 2019.
    SAO_PAULO = timezone(timedelta(hours=-3), "America/Sao_Paulo")


EPOCA = datetime(1970, 1, 1, tzinfo=timezone.utc)
LANCAMENTO_THREADS = datetime(2023, 7, 5, tzinfo=timezone.utc)
BASE64_URL = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"


def agora():
    return datetime.now(SAO_PAULO)


def do_x(post_id):
    numero = int(post_id)
    if not 0 < numero < 2**64:
        raise ValueError("id do x inválido")
    ms = (numero >> 22) + 1288834974657
    return EPOCA + timedelta(milliseconds=ms)


def ler_data(texto):
    if isinstance(texto, str) and 0 < len(texto) <= 100:
        try:
            try:
                data = datetime.fromisoformat(texto)
            except ValueError:
                data = parsedate_to_datetime(texto)
            return (data if data.tzinfo is not None else data.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)
        except (ValueError, TypeError, OverflowError):
            pass
    return None


def _data_codigo_threads(codigo, instante):
    if len(codigo) < 11:
        return None
    numero = 0
    for caractere in codigo[:11]:
        digito = BASE64_URL.find(caractere)
        if digito < 0:
            return None
        numero = numero * 64 + digito
    data = EPOCA + timedelta(milliseconds=(numero >> 23) + 1314220021721)
    if LANCAMENTO_THREADS <= data <= instante + timedelta(minutes=10):
        return data
    return None


def do_threads(codigo, resultado, instante):
    return (_data_codigo_threads(codigo, instante) or ler_data(resultado.get("published_date"))
            or ler_data(resultado.get("publishedDate")))


def recente(postado_em, instante):
    return instante - timedelta(days=14) <= postado_em <= instante + timedelta(minutes=10)


def iso(instante):
    return instante.astimezone(timezone.utc).isoformat(timespec="microseconds")
