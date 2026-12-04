import os
from contextlib import asynccontextmanager
from fastapi import FastAPI, Query, Request

try:
    from .stock_suggest import ROOT, SearchEngine
except ImportError:  # Support running from the suggest/ directory as a standalone app.
    from stock_suggest import ROOT, SearchEngine

@asynccontextmanager
async def lifespan(app):
    app.state.engine = SearchEngine(
        os.getenv("STOCK_DATA_PATH", ROOT / "stock_list.txt"),
        os.getenv("PINYIN_DICT_PATH", ROOT / "pinyin_dict.txt"),
    )
    yield

app = FastAPI(title='Stock autocomplete', lifespan=lifespan)

@app.get("/search")
@app.get("/stock-search")
@app.get("/api/stock-search")
@app.get("/", include_in_schema=False)
def search(
    request: Request,
    text: str = Query("", max_length=128),
    type: str = "",
    count: int = Query(40, ge=1, le=500),
    recent: str = Query("", max_length=128),
):
    engine = request.app.state.engine
    if not text.strip() and recent:
        codes = tuple(code for code in recent.split(",") if code.isdigit() and len(code) == 6)
        stocks = engine.recent(codes, count)
    else:
        stocks = engine.search(text, tuple(sorted(set(filter(None, type.split(","))))), count)
    return {"code": 0, "message": "OK", "status": "success", "info": {"stocks": [stock.output() for stock in stocks]}}


@app.get("/health")
def health(request: Request):
    return {"status": "ok", "stocks": len(request.app.state.engine.stocks)}


@app.get("/translate")
def translate(request: Request, text: str = Query(..., max_length=8)):
    translator = request.app.state.engine.translator
    return {"pinyin": translator.translate(text), "acronyms": translator.translate(text, True)}
