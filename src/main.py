from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.middleware.cors import CORSMiddleware

from src.core.config import settings
from src.core.exception import AppException
from src.core.logging_config import setup_logging
from src.modules.analyze_bot.router import router as analyze_router
from src.modules.chat_bot.router import router as chat_router
from src.modules.docs_suggest_bot.router import router as docs_suggest_router
from src.modules.file_upload.router import router as file_upload_router
from src.modules.file_upload.service import IngestionWorkerSingleton
from src.modules.quiz_gen_bot.router import router as quiz_gen_router
from src.modules.reminder_bot.router import router as reminder_router
from src.modules.status_check.router import router as status_check_router
from src.modules.vector_database.vector_db import VectorDatabaseSingleton
from src.modules.vision_processor.service import VisionProcessService

setup_logging()


@asynccontextmanager
async def lifespan(app: FastAPI):
    await VectorDatabaseSingleton.get().start()
    await IngestionWorkerSingleton.get().start()
    yield
    await IngestionWorkerSingleton.get().stop()
    await VisionProcessService.close()
    await VectorDatabaseSingleton.get().close()


app = FastAPI(
    title=settings.PROJECT_NAME,
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.exception_handler(AppException)
async def custom_exception_handler(request: Request, exc: AppException):
    return JSONResponse(
        status_code=exc.status_code,
        content=exc.detail
    )

app.include_router(analyze_router)
app.include_router(chat_router)
app.include_router(docs_suggest_router)
app.include_router(file_upload_router)
app.include_router(quiz_gen_router)
app.include_router(reminder_router)
app.include_router(status_check_router)