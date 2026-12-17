"""Azure Functions entry point: a workbook lands in the raw container, the pipeline runs."""

import logging
import os

import azure.functions as func

from sable import pipeline, sql
from sable.parsers.template import TemplateError
from sable.storage import BlobStorage
from sable.workbook import MissingCachedValues

app = func.FunctionApp()

# The file itself is wrong: trying again will not help, the person has to fix it.
USER_ERRORS = (pipeline.UnknownLayoutError, TemplateError, MissingCachedValues)


@app.function_name("process_workbook")
@app.blob_trigger(arg_name="blob", path="raw/{name}", connection="LAKE", source=func.BlobSource.EVENT_GRID)
def process_workbook(blob: func.InputStream) -> None:
    handle(blob.name.split("/", 1)[1], blob.read())


def handle(name: str, data: bytes, store=None, connect=sql.connect) -> None:
    if not name.lower().endswith(".xlsx") or not data:  # ADLS also announces empty, unfinished files
        logging.info("ignored %s", name)
        return
    store = store or BlobStorage(os.environ["LAKE__blobServiceUri"], os.environ.get("CURATED", "curated"))
    with store.lock():
        try:
            result = pipeline.run(data, name.rsplit("/", 1)[-1], store)
        except USER_ERRORS as e:
            store.write(f"rejected/{name}.txt", str(e).encode())
            logging.error("rejected %s: %s", name, e)
            return
        con = connect()
        try:
            n = sql.load(con, result.gold, name)
        finally:
            con.close()
    logging.info("loaded %s as %s %s: %d rows", name, result.layout, result.periods, n)
