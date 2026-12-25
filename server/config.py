import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / '.env')
DB_PATH = ROOT / os.getenv('STUDY_DB', 'data/study.sqlite3')
SEED_EXAMPLES = os.getenv('STUDY_EXAMPLES', '1') == '1'
TIMEZONE = ZoneInfo(os.environ['STUDY_TIMEZONE']) if os.getenv('STUDY_TIMEZONE') else None
MODEL = os.getenv('LLM_MODEL', '').strip()
BASE_URL = os.getenv('LLM_BASE_URL', 'https://api.openai.com/v1').rstrip('/')
API_KEY = os.getenv('LLM_API_KEY', '')
MODEL_ID = f'{BASE_URL}::{MODEL}' if MODEL else ''
EMBED_MODEL = os.getenv('EMBEDDING_MODEL', '').strip()
EMBED_URL = os.getenv('EMBEDDING_BASE_URL', BASE_URL).rstrip('/')
EMBED_KEY = os.getenv('EMBEDDING_API_KEY', API_KEY if BASE_URL == EMBED_URL else '')
EMBED_ID = f'{EMBED_URL}::{EMBED_MODEL}' if EMBED_MODEL else ''
EMBED_QUERY_INSTRUCTION = os.getenv(
    'EMBEDDING_QUERY_INSTRUCTION',
    'Given a question, retrieve relevant learning material and related concepts.')
RERANK_MODEL = os.getenv('RERANK_MODEL', '').strip()
RERANK_URL = os.getenv('RERANK_BASE_URL', EMBED_URL).strip().rstrip('/')
# 仅完全相同的服务地址可以沿用凭据。显式留空密钥时也不发请求。
RERANK_KEY = os.getenv('RERANK_API_KEY', (EMBED_KEY if RERANK_URL == EMBED_URL else '')
                       or (API_KEY if RERANK_URL == BASE_URL else '')).strip()
SEARCH_ASSIST = os.getenv('STUDY_SEARCH_ASSIST', '1') == '1'
PASS_SCORE = 80

# 语音服务独立配置，不复用聊天服务的密钥。
VOICE_PROVIDER = os.getenv('VOICE_PROVIDER', 'cloud').strip().lower()
VOICE_BASE_URL = os.getenv('VOICE_BASE_URL', '').strip().rstrip('/')
VOICE_MODEL = os.getenv('VOICE_MODEL', '').strip()
VOICE_API_KEY = os.getenv('VOICE_API_KEY', '').strip()
VOICE_STT_PATH = os.getenv(
    'VOICE_STT_PATH', '/stt' if VOICE_MODEL == 'grok-stt' else '/audio/transcriptions').strip()
VOICE_REALTIME_MODEL = os.getenv(
    'VOICE_REALTIME_MODEL', 'grok-voice-think-fast-2.0' if VOICE_MODEL == 'grok-stt' else '').strip()


def now() -> datetime:
    return datetime.now(TIMEZONE) if TIMEZONE else datetime.now().astimezone()
