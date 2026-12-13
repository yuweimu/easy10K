"""Shared Markdown table preparation for statement digesters."""

import re
from decimal import Decimal


AMOUNT_UNIT_PATTERN = re.compile(
    r"(?:(?<!编制)(?:金额)?单位(?:[：:]?\s*(?:均为|为))?\s*"
    r"[：:（(]?\s*(?:人民币\s*)?|人民币\s*)"
    r"(百万元|亿元|万元|千元|元)"
)


def split_cells(line: str) -> list[str]:
    return [cell.strip() for cell in re.split(r"(?<!\\)\|", line.strip().strip("|"))]


def table_width_issues(rows: list[list[str]]) -> list[tuple[int, int, int]]:
    """Return rows whose width differs from their table segment's width.

    Extraction keeps the raw rows from each detected table.  A statement may
    contain multiple tables with different note-column layouts, so the width
    is reset whenever another ``项目``/``科目`` header appears. Some PDF
    extractors omit a repeated header between adjacent statement tables; treat
    a sustained run of at least three rows with a different width as a new
    segment, while still flagging isolated width mismatches. If a table has
    no recognizable header, its first row establishes the expected width. The
    returned row numbers are one-based.
    """
    expected_width = None
    issues = []
    index = 0
    while index < len(rows):
        row_number, row = index + 1, rows[index]
        label = row[0].strip() if row else ""
        if label in ("项目", "科目"):
            expected_width = len(row)
            index += 1
            continue
        if expected_width is None:
            expected_width = len(row)
            index += 1
            continue
        if len(row) != expected_width:
            width = len(row)
            run_end = index
            while run_end < len(rows):
                candidate = rows[run_end]
                candidate_label = candidate[0].strip() if candidate else ""
                if candidate_label in ("项目", "科目") or len(candidate) != width:
                    break
                run_end += 1
            if run_end - index >= 3:
                expected_width = width
            else:
                issues.append((row_number, expected_width, width))
        index += 1
    return issues


NUMBER = re.compile(r"[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?")

def clean_cell_text(text: str) -> str:
    """Remove cell formatting and normalize punctuation and trailing formula markers."""
    text = re.sub(r"<br\s*/?>", "", text, flags=re.I)
    return (re.sub(r"\s+", "", text).replace("*", "").replace("，", ",")
            .replace("−", "-").replace("－", "-").replace("–", "-").replace("—", "-")
            .replace("（", "(").replace("）", ")")
            .replace("／", "/").replace("╱", "/")
            .replace("：", ":").rstrip("=＝"))


def parse_cell_amount(text: str) -> Decimal | None:
    value = clean_cell_text(text)
    value = re.sub(r"(?:<sup>\d+</sup>)+$", "", value, flags=re.I)
    # OCR occasionally drops one or more thousands separators inside a
    # grouped integer (for example, 3,747736847.46). If the digits following
    # the first separator form complete three-digit groups, restore them.
    malformed_grouped_integer = re.fullmatch(
        r"([+-]?\d{1,3}),([0-9]{6,})(\.\d+)?", value
    )
    if malformed_grouped_integer:
        leading, trailing, fractional = malformed_grouped_integer.groups()
        if len(trailing) % 3 == 0:
            value = leading + "," + ",".join(
                trailing[index:index + 3] for index in range(0, len(trailing), 3)
            ) + (fractional or "")
    # OCR can misread the thousands separator after a grouped amount as a
    # decimal point (for example, 24,553.431.07 -> 24,553,431.07).
    malformed_grouped_decimal = re.fullmatch(
        r"([+-]?\d{1,3}(?:,\d{3})*)\.(\d{3})\.(\d{2})", value
    )
    if malformed_grouped_decimal:
        integer, extra_group, cents = malformed_grouped_decimal.groups()
        value = f"{integer},{extra_group}.{cents}"
    if value in ("", "-", "--", "/", "不适用", "不适用。"):
        return None
    if value.startswith("(") and value.endswith(")"):
        value = "-" + value[1:-1]
    if not NUMBER.fullmatch(value):
        raise ValueError(f"Invalid amount: {text!r}")
    return Decimal(value.replace(",", ""))


def select_amount_column(cells: list[str], amount_column: int) -> int:
    """Recognize monetary values shifted into the nominal notes column."""
    row_amount_column = amount_column
    if amount_column == 2:
        # Continued PDF tables can lose the notes column while retaining
        # its header and padding at the end of each extracted row. A
        # monetary value here is the current amount, not a note reference.
        candidate = clean_cell_text(cells[1]).strip("()")
        if (NUMBER.fullmatch(candidate) and
                ("," in candidate or re.search(r"\.\d{2,}$", candidate))):
            row_amount_column = 1
    return row_amount_column

def remove_bracket_content(text):
    # 匹配成对的括号（半角、全角圆括号、方括号、大括号、书名号等）及其内部内容
    # .*? 是非贪婪匹配，确保只删到最近的闭合括号
    pattern = r"\(.*?\)|（.*?）|\[.*?\]|【.*?】|\{.*?\}|｛.*?｝|《.*?》"
    return re.sub(pattern, "", text)

def normalize_statement_label(text: str, *, balance_sheet: bool = False) -> str:
    """Normalize a source row label so every statement matches chart items.
    """
    label = replace_raw_aliases(text)
    label = clean_cell_text(re.sub(r"【[^】]*(?:】|$)", "", label))
    label = re.sub(r"^[☆★]+", "", label)
    label = re.sub(r"^(?:[一二三四五六七八九十\d]+[、.．]|\([一二三四五六七八九十\d]+\))+", "", label)
    label = remove_bracket_content(label)
    # Some PDF table extractors retain the punctuation from a numbered row
    # while dropping its numeral (for example ``.持续经营净利润``).
    label = re.sub(r"^[=.．、]+", "", label)
    label = re.sub(r"^(?:其中|加|减):", "", label)
    label = re.sub(r"\([^()]*减少[^()]*\)", "", label)
    label = re.sub(r"\([^)]*(?:亏损|损失)[^)]*\)?$", "", label)
    label = re.sub(r"/?\([亏损]$", "", label)
    label = label.rstrip("/")
    label = re.sub(r"/+(?=额)", "", label)
    label = re.sub(r"\(损失\)/收益$", "收益", label)
    label = label.removesuffix("(支出以负号列示)")
    label = re.sub(r"\((?:人民币)?元(?:/股)?\)", "", label)
    label = re.sub(r"(现金流[入出]小计).*$", r"\1", label)
    
    label = replace_synonyms(label)

    return label.rstrip(":")

def replace_raw_aliases(label: str) -> str:
    label_aliases = {
        "归属于母公司股东的净利润" : [
            "母公司股东的净利润/(亏损)",
            "归属母公司所有者净利润",
        ],
    }

    for canonical, aliases in label_aliases.items():
        for alias in aliases:
            if label == alias:
                return canonical
    return label


def replace_synonyms(label: str) -> str:
    """Replace known label variants with their canonical wording."""
    synonyms = {
        "和": ["以及", "及"],
        "其他": ["其它", "其他的", "其它的"],
        "支付的": ["所支付的", "而支付的"],
        "收到的": ["所收到的", "而收回的", "而收到的", "取得的", "收回的"],
        "归属" : ["归属于", "归属于:"],
        "净额" : ["净额合计", "净额小计", "净额总计"],
        "收益" : ["收益合计", "收益小计", "收益总计", "收益总额"],
        "金额" : ["金额合计", "金额小计", "金额总计"],
        "净额" : ["净额合计", "净额小计", "净额总计"],
        "权益": ["权益合计"],

        "现金": ["现金净额"],
        "现金流量": ["现金流量净额"],
        "本期" : ["本年"],
        "期初" : ["年初"],
        "期末" : ["年末"],
        "母公司所有者" : [
            "母公司所有者的",
            "母公司股东的",
            "母公司股东",
            "上市公司股东的",
            "上市公司股东",
            "上市公司所有者的"
            "上市公司所有者"
        ],
        
        "设定收益计划" : ["设定受益计划"],
        "所有者权益" : ["股东权益"],
        "归属母公司所有者权益" : [
            "归属母公司所有者所有者权益",
        ],

        "公允价值变动损益" : ["公允价值变动收益"],

        "投资收益" : [
            "投资/收益",
            "投资损失",
            "投资损益",
        ],

        "利息收入" : [
            "财务费用中的利息收入",
        ],
        "活动产生的现金" : [
            "活动/产生的现金",

            "活动产生(使用)的现金",
            "活动产生/(使用)的现金",

            "活动(使用)产生的现金",
            "活动(使用)/产生的现金",

            "活动(所用)产生的现金",
            "活动(所用)/产生的现金",

            "活动产生(所用)的现金",
            "活动产生/(所用)的现金",

            "活动产生使用的现金",
            "活动所用的现金",
            "活动使用的现金",
        ],

        "买入返售金融资产净减少额" : [
            "买入返售金融资产款净减少额",
        ],
        "购买子公司": ["取得子公司", "收购子公司"],
        "与投资活动有关的": ["与投资有关的"],

        "公允价值变动损益" : [
            "公允价值变动收益",
            "公允价值变动(损失)收益",
            "公允价值变动收益/损失",
            "公允价值变动损失",
        ],

        "信用减值损失" : [
            "信用减值损益",
            "信用减值损失(转回以负号列示)",
            "信用减值损失/(转回)",
            "信用减值(转回)/损失",
            "信用减值/转回",
            "信用减值转回",
        ],
        "资产减值损益" : [
            "资产减值损失",
            "资产减值利得",
            "资产减值利得(损失)",
            "资产减值转回",
            "资产减值/转回",
        ],
        "资产处置损益" : [
            "资产处置收益",
            "资产处置损失",
            "资产处置/收益",
        ],

        "财务费用" : [
            "财务收入(费用)",
            "财务费用(收入)",
            "财务(费用)收入",
            "财务费用-净额",
            "财务费用(收益以“-”号填列)",
            "财务费用(加：收入)",
            "财务净收益",
            "财务收入",
        ],
        "的影响" : [
            "的影响额",
        ],

        "母公司所有者净利润" : [
            "归属母公司所有者净利润",
            "净利润归属母公司所有者",
        ],
        "贷款和垫款": [
            "垫款和贷款",
            "垫款和垫款",
        ],
        "一年内" : ["1年内"],

        "偿还租赁负债支付的现金" : [
            "偿还租赁负债本金支付的现金",
            "偿付租赁负债的本金和利息支付的现金",
            "偿付租赁负债的本金和利息",
        ],
        "联营和合营" : ["合营和联营"],
        "联营和合营企业" : [
            "联营和合营企业的",
            "联营公司和合营公司的",
            "联营公司和合营公司",
            "联营企业和合营企业的",
            "联营企业和合营企业",
            "合营企业和联营企业的",
            "合营企业和联营企业"
            "合营和联营企业的"
            "合营和联营企业"
        ],
        "取得借款收到的现金" : [
            "借款所收到的现金",
        ],
        "汇率变动对现金和现金等价物的影响" : ["汇率变动对现金的影响"],

        "期初现金和现金等价物余额" : [
            "加：期初现金及现金等价物余额",
            "加：现金及现金等价物－年初余额",
            "加：现金及现金等价物－期初余额",
            "加:年初现金和现金等价物余额",
            "年初现金和现金等价物余额",

        ],
        "现金和现金等价物净" : [ # remove 本期/本年
            "本期现金和现金等价物净",
            "本年现金及现金等价物净"
        ], 
        "现金和现金等价物净增加额" : [
            "现金和现金等价物净/增加额", # (减少) has been moved earlier
            "现金和现金等价物净变动额",
            "现金和现金等价物的变动净额",
            "现金和现金等价物净减少额",
        ],

        "期末现金和现金等价物余额" : [
            "年末现金和现金等价物余额",
            "现金及现金等价物－年末余额",
            "现金及现金等价物－期末余额",
        ],
        "有关的" : ["相关的"],
        "经营单位": ["营业单位", "业务单位"],
        "子公司" : [
            "子公司和其他经营单位",
        ],

        "汇兑损益" : [
            "汇兑收益",
            "汇兑(损失)/收益",
            "汇兑及汇率产品净损失",
            "汇兑收益/(损失)",
            "汇兑损失",
        ],
        "以公允价值计量" : ["分类为以公允价值计量"],
        "将重分类" : [
            "以后将重分类",
        ],
        "不能重分类" : [
            "以后不能重分类",
        ],
        "其他综合收益" : ["本期其他综合收益", "其他综合损失"],
        "其他综合收益的税后净额" : [
            "其他综合收益总额",
            "其他综合收益合计",
            "其他综合收益小计",
            "其他综合损失的税后净额",
            "其他综合亏损的税后净额",
        ],
        
        "归属母公司所有者的综合收益总额" : [
            "本期综合收益总额归属母公司所有者",
        ],
        "基本每股收益" : [
            "基本每股收益(元",
            "基本每股收益注",
            "基本每股收益-元/股",
            "基本每股亏损",
        ],
        "稀释每股收益" : [
            "稀释每股收益注",
            "稀释每股收益-元/股",
            "稀释每股亏损",
        ],
        "取得子公司" : ["购买子公司", "收购子公司"],
        "收到的现金" : [
            "收到的现金及现金等价物",
            "收回的现金",
        ],
        "收到其他与经营活动有关的现金" : [
            "收到的其他与经营活动有关现金",
            "收到的其他与经营活动有关的现金",
        ],
        "收到其他与投资活动有关的现金" : [
            "收到的其他与投资有关的现金",
            "收到的其他与投资活动有关的现金",
        ],
        "吸收存款" : ["客户存款"],
        "吸收存款和同业存放净减少额" : [
            "客户存款和同业存放款项净减少额",
            "客户存款和同业款项净减少额",
            "客户存款和同业及其他金融机构存放款项净减少额",
            "客户存款和同业存款净减少额",
        ],
        "分配股利、利润或偿付利息支付的现金" : [
            "分配股利、利润和偿付利息支付的现金",
            "分配股利或偿付利息支付的现金",
            "分配股利、利润支付的现金",
        ],
        "收到其他与筹资活动有关的现金" : [
            "收到其他与筹资活动相关的现金",
            "收到的其他与筹资活动有关的现金",
        ],
    }
    for canonical, variants in synonyms.items():
        for variant in variants:
            label = label.replace(variant, canonical)
    return label
