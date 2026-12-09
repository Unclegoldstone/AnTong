"""启动：python main.py；单 worker 运行，使增量权重在本机服务内只加载一份。"""
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from api.configuration import router as configuration_router
from api.routes import router
from api.violations import router as violation_router
from runtime.speakers import speakers
from common.config import ORIGINS
from runtime.manager import manager


@asynccontextmanager
async def lifespan(app):
    yield
    for task in list(manager.tasks.values()):
        task.stop.set()
    speakers.close()


app = FastAPI(title="安瞳视频分析后端", version="0.1.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=ORIGINS, allow_methods=["GET", "POST"], allow_headers=["*"])
app.include_router(router)
app.include_router(configuration_router)
app.include_router(violation_router)

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8000, ws="wsproto")
