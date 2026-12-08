"""Modelo da planilha de inclusões em lote de uma empresa, para preencher e importar.

Uma aba INCLUSÕES com as colunas que a importação lê, e listas para escolher o
solicitante, o status, o plano e a filial (as opções da própria empresa). As
opções ficam numa aba escondida, LISTAS, que a importação ignora. Preenchido,
o modelo volta pela tela de importação, com a prévia de sempre.
"""

from dataclasses import dataclass
from io import BytesIO

from django.utils.text import slugify
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter, quote_sheetname
from openpyxl.worksheet.datavalidation import DataValidation

from apolices.models import Contrato
from clientes.models import Cliente, Contato
from movimentacoes.planilha import DEPENDENTE

ABA = "INCLUSÕES"
# A aba das opções das listas; a importação não a lê.
ABA_DAS_LISTAS = "LISTAS"
STATUS = ["Pendente", "Processado"]
# As linhas preparadas com as listas e os formatos (a importação aceita até 2.000).
LINHAS = 500
PRIMEIRA = 3
ULTIMA = PRIMEIRA + LINHAS - 1


@dataclass(frozen=True)
class Coluna:
    titulo: str
    largura: int
    formato: str = ""
    ajuda: str = ""


TEXTO = "@"
DATA = "DD/MM/YYYY"


class ModeloDePlanilha:
    """O modelo de uma empresa: as colunas da importação, com as listas dela."""

    def __init__(self, cliente: Cliente) -> None:
        self.cliente = cliente
        self.listas = {
            "SOLICITANTE": self._solicitantes(),
            "STATUS": STATUS,
            "PLANO": self._planos(),
            "FILIAL": self._filiais(),
        }

    def _solicitantes(self) -> list[str]:
        if not self.cliente.eh_empresa:
            return []
        contatos = Contato.objects.filter(cliente=self.cliente).order_by("nome")
        return list(dict.fromkeys(contato.nome for contato in contatos))

    def _planos(self) -> list[str]:
        """O nome de cada plano em vigor, como a coluna PLANO da importação aceita."""
        contratos = (
            Contrato.objects.de_pessoas()
            .vigentes()
            .filter(cliente=self.cliente)
            .prefetch_related("planos")
            .order_by("ramo__nome", "produto", "numero")
        )
        nomes = []
        for contrato in contratos:
            planos = contrato.planos_ativos
            nomes += [plano.nome for plano in planos] if planos else [contrato.nome_do_plano]
        return list(dict.fromkeys(nomes))

    def _filiais(self) -> list[str]:
        unidades = list(self.cliente.unidades.all()) if self.cliente.eh_empresa else []
        if len(unidades) <= 1:
            return []
        return sorted(dict.fromkeys(str(unidade) for unidade in unidades))

    @property
    def colunas(self) -> list[Coluna]:
        colunas = [
            Coluna("SOLICITANTE", 22, ajuda="Escolha o contato do RH que pediu."),
            Coluna("STATUS", 12, ajuda="Pendente fica em análise; Processado já entra no plano."),
            Coluna(
                "CADASTRO",
                14,
                TEXTO,
                f"Titular: a matrícula. Dependente: escolha {DEPENDENTE}.",
            ),
            Coluna("NOME", 34),
            Coluna("CPF", 16, TEXTO, "Só os números ou com pontos e traço."),
            Coluna("DATA DE NASCIMENTO", 20, DATA, "dd/mm/aaaa"),
            Coluna("PLANO", 18, ajuda="Escolha o plano da empresa."),
            Coluna("DATA DIGITAÇÃO", 16, DATA, "Dia do envio à operadora (dd/mm/aaaa)."),
            Coluna("INICIO", 12, DATA, "Início de vigência. Vazio: dia 1º do mês seguinte."),
            Coluna("CARTEIRINHA", 22, TEXTO),
            Coluna("OBSERVAÇÃO", 40),
        ]
        if self.listas["FILIAL"]:
            colunas.append(Coluna("FILIAL", 28, ajuda="Escolha a filial do titular novo."))
        return colunas

    @property
    def nome_do_arquivo(self) -> str:
        return f"modelo-inclusoes-{slugify(self.cliente.nome)}.xlsx"

    def gerar(self) -> bytes:
        livro = Workbook()
        folha = livro.active
        folha.title = ABA
        listas = livro.create_sheet(ABA_DAS_LISTAS)
        listas.sheet_state = "hidden"
        self._escrever(folha, self._escrever_listas(listas))
        arquivo = BytesIO()
        livro.save(arquivo)
        return arquivo.getvalue()

    def _escrever_listas(self, folha) -> dict[str, str]:
        """Escreve cada lista numa coluna e devolve o intervalo de cada uma."""
        intervalos = {}
        listas = {**self.listas, "CADASTRO": [DEPENDENTE]}
        for numero, (titulo, opcoes) in enumerate(listas.items(), start=1):
            letra = get_column_letter(numero)
            folha.cell(1, numero, titulo)
            for linha, opcao in enumerate(opcoes, start=2):
                celula = folha.cell(linha, numero, opcao)
                celula.data_type = "s"  # nunca uma fórmula, mesmo começando com "="
            if opcoes:
                fim = len(opcoes) + 1
                intervalos[titulo] = f"{quote_sheetname(ABA_DAS_LISTAS)}!${letra}$2:${letra}${fim}"
        return intervalos

    def _escrever(self, folha, intervalos: dict[str, str]) -> None:
        colunas = self.colunas
        folha.append(
            [
                f"Inclusões em lote · {self.cliente} · preencha a partir da linha 3 "
                "e importe em Movimentações › Planilha mensal › Importar"
            ]
        )
        folha.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(colunas))
        folha["A1"].font = Font(bold=True, size=12)
        folha["A1"].alignment = Alignment(horizontal="left")
        folha.append([coluna.titulo for coluna in colunas])
        for numero, coluna in enumerate(colunas, start=1):
            letra = get_column_letter(numero)
            folha.cell(2, numero).font = Font(bold=True)
            folha.column_dimensions[letra].width = coluna.largura
            if coluna.formato:
                for linha in range(PRIMEIRA, ULTIMA + 1):
                    folha.cell(linha, numero).number_format = coluna.formato
            validacao = self._validacao(coluna, intervalos.get(coluna.titulo))
            if validacao is not None:
                folha.add_data_validation(validacao)
                validacao.add(f"{letra}{PRIMEIRA}:{letra}{ULTIMA}")
        folha.freeze_panes = "A3"

    @staticmethod
    def _validacao(coluna: Coluna, intervalo: str | None) -> DataValidation | None:
        if intervalo:
            # Na CADASTRO a lista só sugere "Dependente": a matrícula é digitada.
            livre = coluna.titulo == "CADASTRO"
            validacao = DataValidation(
                type="list",
                formula1=intervalo,
                allow_blank=True,
                showErrorMessage=not livre,
                errorTitle=coluna.titulo,
                error="Escolha uma opção da lista.",
            )
        elif coluna.formato == DATA:
            validacao = DataValidation(
                type="date",
                operator="between",
                formula1="DATE(1900,1,1)",
                formula2="DATE(2100,12,31)",
                allow_blank=True,
                showErrorMessage=True,
                errorTitle=coluna.titulo,
                error="Digite a data como dd/mm/aaaa.",
            )
        elif coluna.ajuda:
            validacao = DataValidation(allow_blank=True)
        else:
            return None
        if coluna.ajuda:
            validacao.showInputMessage = True
            validacao.promptTitle = coluna.titulo[:32]
            validacao.prompt = coluna.ajuda
        return validacao
