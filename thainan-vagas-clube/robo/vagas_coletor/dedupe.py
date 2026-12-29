"""SQLite de observações, dedupe e confirmação. Não guarda a saída da IA."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from difflib import SequenceMatcher
from hashlib import sha256

from . import datas, filtro

PENDENTE = "pendente"
CONFIRMADO = "confirmado"
REJEITADO = "rejeitado"
NAO_VAGA = "nao"
JANELA_AUTOR = timedelta(days=7)


@dataclass(frozen=True)
class Visto:
    postado_em: datetime
    data_aproximada: bool
    estado: str


@dataclass(frozen=True)
class Impressao:
    texto: str
    palavras: tuple


def imprimir(titulo, trecho):
    texto = filtro.normalizar(titulo) + "\n" + filtro.normalizar(trecho)
    return Impressao(sha256(texto.encode()).hexdigest(),
                     tuple(sha256(p.encode()).hexdigest()[:16] for p in texto.split()[:100]))


def parecidas(a, b):
    return min(len(a), len(b)) >= 5 and SequenceMatcher(None, a, b, autojunk=False).ratio() >= 0.85


class Banco:
    def __init__(self, conexao):
        self.db = conexao
        self.selecionados = {}
        conexao.executescript("""
            PRAGMA secure_delete = ON;
            CREATE TABLE IF NOT EXISTS posts (
                rede TEXT NOT NULL, post_id TEXT NOT NULL, visto_em TEXT NOT NULL,
                postado_em TEXT, estado TEXT NOT NULL DEFAULT 'pendente',
                post_url TEXT, impressao TEXT, sinais TEXT, trecho TEXT,
                PRIMARY KEY (rede, post_id)
            );
            CREATE INDEX IF NOT EXISTS posts_impressao ON posts (impressao) WHERE impressao IS NOT NULL;
        """)

    def observar(self, post, data_publicada, instante):
        with self.db:
            self.db.execute("""
                INSERT INTO posts (rede, post_id, visto_em, postado_em) VALUES (?, ?, ?, ?)
                ON CONFLICT (rede, post_id) DO UPDATE SET postado_em = COALESCE(
                    MIN(posts.postado_em, excluded.postado_em), posts.postado_em, excluded.postado_em)
            """, (*post.chave, datas.iso(instante), datas.iso(data_publicada) if data_publicada else None))
            visto, publicado, estado = self.db.execute("""
                SELECT visto_em, postado_em, estado FROM posts WHERE rede = ? AND post_id = ?
            """, post.chave).fetchone()
        return Visto(datas.ler_data(publicado or visto), publicado is None, estado)

    def limpar(self, instante):
        # A chave e a data da primeira visão impedem reenvio/rejuvenescimento de posts sem data.
        with self.db:
            self.db.execute("""
                UPDATE posts SET post_url = NULL, impressao = NULL, sinais = NULL, trecho = NULL
                WHERE post_url IS NOT NULL AND visto_em <= ?
            """, (datas.iso(instante - timedelta(days=30)),))

    def preparar(self, post, visto, titulo, trecho, sinais):
        if visto.estado != PENDENTE or post.chave in self.selecionados:
            return False
        impressao = imprimir(titulo, trecho)
        if self.db.execute("SELECT 1 FROM posts WHERE estado = ? AND impressao = ? LIMIT 1",
                           (CONFIRMADO, impressao.texto)).fetchone():
            return False
        data = visto.postado_em
        autor = post.post_url.rsplit("/", 1)[0].lower() + "/"
        confirmados = self.db.execute("""
            SELECT sinais FROM posts WHERE estado = ? AND rede = ?
                AND substr(post_url, 1, ?) = ? COLLATE NOCASE
                AND COALESCE(postado_em, visto_em) BETWEEN ? AND ?
        """, (CONFIRMADO, post.rede, len(autor), autor, datas.iso(data - JANELA_AUTOR), datas.iso(data + JANELA_AUTOR)))
        if any(parecidas(impressao.palavras, sinais_db.split()) for sinais_db, in confirmados):
            return False
        for outra, data_outra, autor_outro in self.selecionados.values():
            if (impressao.texto == outra.texto or (autor == autor_outro and abs(data - data_outra) <= JANELA_AUTOR
                    and parecidas(impressao.palavras, outra.palavras))):
                return False
        self.selecionados[post.chave] = (impressao, data, autor)
        with self.db:
            self.db.execute("""
                UPDATE posts SET post_url = ?, impressao = ?, sinais = ?, trecho = ? WHERE rede = ? AND post_id = ?
            """, (post.post_url, impressao.texto, " ".join(impressao.palavras), sinais.trecho_minimo, *post.chave))
        return True

    def marcar(self, chaves, estado):
        with self.db:
            self.db.executemany("UPDATE posts SET estado = ? WHERE rede = ? AND post_id = ?",
                                ((estado, rede, post_id) for rede, post_id in chaves))
