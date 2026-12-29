import os
from pathlib import Path
from urllib.parse import urlsplit

from . import aliexpress, amazon, buscape, lead, links, rede, validade
from .estado import ler_segredo

LIMITE_LOJAS_POR_ITEM = 8
LIMITE_LEADS_POR_ITEM = 6


def chaves_ali(data):
    return tuple(ler_segredo(Path(os.environ.get(env, data / "segredos" / nome))) for env, nome in (
        ("ALI_APPKEY_FILE", "ali-appkey"), ("ALI_SECRET_FILE", "ali-secret"),
    ))


def selecionar(candidatas, afiliadas, so_afiliadas):
    ordenadas = sorted(candidatas, key=lambda c: (so_afiliadas and c[0] not in afiliadas, c[1].preco_centavos,
                                                 c[0] not in afiliadas, c[0]))
    lojas = {}
    for loja, lido, url in ordenadas:
        if loja in lojas or (lojas and loja not in afiliadas):
            continue
        lojas[loja] = (lido, url)
        if len(lojas) == LIMITE_LOJAS_POR_ITEM:
            break
    return lojas


def consolidar(item, leituras, afiliadas, referencias, agora, resolver=None):
    conhecidas = links.conhecidas(item)
    so_afiliadas = bool((item.get("buscape") or {}).get("so_afiliadas"))
    cache = getattr(resolver, "cache", {})
    candidatas, pendentes = [], []
    for lido in leituras:
        if lido is None or not validade.valida(lido.quando, agora):
            continue
        oid = str(lido.oid or "")
        tem_lead = resolver is not None and 0 < len(oid) <= lead.MAX_OID
        destino = links.destino_loja(lido.url) or (tem_lead and links.destino_loja(cache.get(oid)))
        if destino:
            loja = links.loja_do_host(urlsplit(destino).hostname)
            url = conhecidas.get(loja) or links.limpa(destino)
        else:
            loja = links.nome_loja(lido.loja)
            if not 1 <= len(loja) <= 40:
                continue
            url = None if lido.url else conhecidas.get(loja)
        if url:
            candidatas.append((loja, lido, url))
        elif tem_lead and not destino:
            pendentes.append((loja not in afiliadas, lido, oid))

    lojas = selecionar(candidatas, afiliadas, so_afiliadas)
    consultados = set()

    def precisa_consultar(lido, oid):
        if oid in consultados:
            return False
        if not lojas or (len(lojas) < LIMITE_LOJAS_POR_ITEM
                         and (so_afiliadas or any(loja not in lojas for loja in afiliadas))):
            return True
        pior, _ = next(reversed(lojas.values()))
        return lido.preco_centavos < pior.preco_centavos

    # O rótulo só ordena. Reavalie todos os pendentes: uma afiliada pode tirar a não afiliada e abrir vaga.
    pendentes.sort(key=lambda p: (p[0], p[1].preco_centavos))
    for _ in range(LIMITE_LEADS_POR_ITEM):
        oid = next((oid for _, lido, oid in pendentes if precisa_consultar(lido, oid)), None)
        if oid is None:
            break
        consultados.add(oid)
        try:
            destino = resolver.resolver(oid)
        except rede.Limite:
            break  # Os leads pendentes usam a mesma fonte do Buscapé.
        if url := links.limpa(destino):
            loja = links.loja_do_host(urlsplit(url).hostname)
            url = conhecidas.get(loja) or url
            candidatas.extend((loja, lido, url) for _, lido, outro_oid in pendentes if outro_oid == oid)
            lojas = selecionar(candidatas, afiliadas, so_afiliadas)
    else:
        if cortados := len({oid for _, lido, oid in pendentes if precisa_consultar(lido, oid)}):
            print(f"item {item['id']}: {cortados} leads não verificados pelo limite", flush=True)

    precos = []
    for loja, (lido, url) in lojas.items():
        referencia = referencias.get(loja, 0)
        precos.append({
            "item_id": item["id"], "loja": loja, "preco_centavos": lido.preco_centavos,
            "preco_de_centavos": None,  # Só o servidor pode calcular o "de" pelo histórico.
            "url": url, "quando": validade.iso(lido.quando), "fonte": lido.fonte,
            "em_revisao": lido.preco_centavos * 5 < referencia * 2,
        })
    return precos


def ler_sem_limite(ler, *args):
    try:
        return ler(*args)
    except rede.Limite:
        return None


def coletar(data, itens, afiliadas, referencias, *, cliente, simular=False):
    resolver = lead.Resolver(cliente, data / "leads.json", gravar=not simular)
    chave, segredo = chaves_ali(data)
    for item in itens:
        leituras = ler_sem_limite(buscape.coletar, item.get("buscape"), cliente) or []
        leituras.extend(ler_sem_limite(amazon.ler, asin, cliente) for asin in item.get("amazon", []))
        if item.get("aliexpress") and chave and segredo:
            leituras.append(ler_sem_limite(aliexpress.ler, item["aliexpress"], cliente, chave, segredo))
        # TikTok e AliExpress por SKU ficam sem leitura nova nesta versão.
        yield consolidar(item, leituras, afiliadas, referencias.get(item["id"], {}), validade.agora(), resolver)
