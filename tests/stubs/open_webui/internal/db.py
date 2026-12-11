from contextlib import asynccontextmanager
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
import os
PATH = os.environ.get('TEST_DB', '/tmp/kbss_test.db')
engine = create_engine(f'sqlite:///{PATH}')
_aeng = create_async_engine(f'sqlite+aiosqlite:///{PATH}')
_S = async_sessionmaker(_aeng, expire_on_commit=False)
@asynccontextmanager
async def get_async_db_context(db=None):
    async with _S() as s:
        yield s
