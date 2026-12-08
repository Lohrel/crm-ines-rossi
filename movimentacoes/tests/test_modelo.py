"""Modelo da planilha de inclusões em lote, com as listas da empresa (dados fictícios)."""

from datetime import datetime
from io import BytesIO

import pytest
from django.urls import reverse
from openpyxl import load_workbook

from apolices.models import Plano
from beneficiarios.models import Beneficiario
from beneficiarios.tests.fixtures import contrato
from movimentacoes.importacao import IMPORTAR, Importacao, ler_planilha
from movimentacoes.modelo import ModeloDePlanilha
from movimentacoes.models import Movimentacao

pytestmark = pytest.mark.django_db

URL = reverse("movimentacoes:modelo_planilha")


@pytest.fixture
def planos(empresa, seguradora, matriz, filial, dental):
    saude = contrato(empresa, seguradora, "Saúde", "B-1", [matriz, filial])
    Plano.objects.create(contrato=saude, nome="TNPQ")
    Plano.objects.create(contrato=saude, nome="TNP4")
    return saude


def opcoes(livro, coluna: str) -> list[str]:
    listas = livro["LISTAS"]
    titulos = [celula.value for celula in listas[1]]
    numero = titulos.index(coluna) + 1
    valores = [
        linha[0]
        for linha in listas.iter_rows(min_row=2, min_col=numero, max_col=numero, values_only=True)
    ]
    return [valor for valor in valores if valor]


def validacoes(folha) -> dict[str, str]:
    """A primeira célula de cada lista e a origem das opções."""
    return {
        str(validacao.sqref).split(":")[0]: validacao.formula1
        for validacao in folha.data_validations.dataValidation
        if validacao.type == "list"
    }


def test_modelo_com_as_listas_da_empresa(empresa, filial, contato_rh, planos):
    modelo = ModeloDePlanilha(empresa)
    assert modelo.nome_do_arquivo == "modelo-inclusoes-supermercados-exemplo.xlsx"
    livro = load_workbook(BytesIO(modelo.gerar()))
    assert livro.sheetnames == ["INCLUSÕES", "LISTAS"]
    assert livro["LISTAS"].sheet_state == "hidden"
    folha = livro["INCLUSÕES"]
    assert [celula.value for celula in folha[2]] == [
        "SOLICITANTE",
        "STATUS",
        "CADASTRO",
        "NOME",
        "CPF",
        "DATA DE NASCIMENTO",
        "PLANO",
        "DATA DIGITAÇÃO",
        "INICIO",
        "CARTEIRINHA",
        "OBSERVAÇÃO",
        "FILIAL",
    ]
    assert opcoes(livro, "SOLICITANTE") == ["Carla RH"]
    assert opcoes(livro, "STATUS") == ["Pendente", "Processado"]
    # O dental não tem planos cadastrados: vale o número do contrato; a saúde tem dois.
    assert opcoes(livro, "PLANO") == ["D-1", "TNP4", "TNPQ"]
    assert opcoes(livro, "FILIAL") == ["Exemplo Centro", "Supermercados Exemplo Ltda"]
    assert validacoes(folha) == {
        "A3": "'LISTAS'!$A$2:$A$2",
        "B3": "'LISTAS'!$B$2:$B$3",
        "C3": "'LISTAS'!$E$2:$E$2",
        "G3": "'LISTAS'!$C$2:$C$4",
        "L3": "'LISTAS'!$D$2:$D$3",
    }
    # CPF como texto, para o zero da frente não sumir; datas em dd/mm/aaaa.
    assert folha["E3"].number_format == "@" and folha["F3"].number_format == "DD/MM/YYYY"


def test_cliente_com_uma_unidade_sem_filial_nem_contatos(empresa, matriz, seguradora):
    contrato(empresa, seguradora, "Saúde", "S-9", [matriz])
    livro = load_workbook(BytesIO(ModeloDePlanilha(empresa).gerar()))
    folha = livro["INCLUSÕES"]
    assert "FILIAL" not in [celula.value for celula in folha[2]]
    assert opcoes(livro, "SOLICITANTE") == []
    assert "A3" not in validacoes(folha)


def test_modelo_preenchido_volta_pela_importacao(
    empresa, usuario, matriz, filial, contato_rh, titular, planos
):
    livro = load_workbook(BytesIO(ModeloDePlanilha(empresa).gerar()))
    folha = livro["INCLUSÕES"]
    digitada, inicio = datetime(2026, 12, 5), datetime(2027, 1, 1)
    linhas = [
        [
            "Carla RH",
            "Pendente",
            "9001",
            "Dora Nova",
            "123.456.789-09",
            datetime(1990, 5, 4),
            "TNPQ",
            digitada,
            inicio,
            "",
            "",
            "Supermercados Exemplo Ltda",
        ],
        ["Carla RH", "Pendente", "", "Ana Titular", "", None, "D-1", digitada, None, "", "", ""],
    ]
    for numero, linha in enumerate(linhas, start=3):
        for coluna, valor in enumerate(linha, start=1):
            folha.cell(numero, coluna, valor)
    arquivo = BytesIO()
    livro.save(arquivo)
    arquivo.seek(0)
    lidas, avisos = ler_planilha(arquivo)
    assert avisos == []  # a aba LISTAS fica de fora sem aviso
    resultados = Importacao(empresa, lidas, usuario).gravar()
    assert [resultado.situacao for resultado in resultados] == [IMPORTAR, IMPORTAR]
    dora = Beneficiario.objects.get(nome="Dora Nova")
    assert (dora.cpf, dora.unidade) == ("12345678909", matriz)
    assert Movimentacao.objects.get(beneficiario=dora).plano.nome == "TNPQ"
    assert Movimentacao.objects.get(beneficiario=titular).contrato.numero == "D-1"


def test_baixar_o_modelo(logado, empresa, planos):
    resposta = logado.post(URL, {"cliente": empresa.pk})
    assert resposta.status_code == 200
    assert "modelo-inclusoes-supermercados-exemplo.xlsx" in resposta["Content-Disposition"]
    assert resposta["Cache-Control"] == "private, no-store"
    livro = load_workbook(BytesIO(b"".join(resposta.streaming_content)))
    assert livro.sheetnames == ["INCLUSÕES", "LISTAS"]


def test_baixar_o_modelo_sem_escolher_a_empresa(logado):
    resposta = logado.post(URL, {"cliente": ""}, follow=True)
    assert "Escolha a empresa para baixar o modelo." in resposta.content.decode()
    assert logado.get(URL).status_code == 302


def test_botao_na_tela_de_importacao(logado, empresa, planos):
    pagina = logado.get(reverse("movimentacoes:importar_planilha")).content.decode()
    assert f'formaction="{URL}"' in pagina and "Baixar modelo" in pagina


def test_modelo_exige_login(client, empresa):
    resposta = client.post(URL, {"cliente": empresa.pk})
    assert resposta.status_code == 302 and "/entrar/" in resposta["Location"]
