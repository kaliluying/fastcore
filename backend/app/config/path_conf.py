from pathlib import Path

# 项目根目录
BASE_DIR = Path(__file__).parent.parent.parent

# alembic 迁移文件存放路径
ALEMBIC_VERSION_DIR = BASE_DIR / "app" / "alembic" / "versions"

# 日志文件路径
LOG_DIR = BASE_DIR / "logs"

# 静态资源目录与上传目录由 settings 统一提供（STATIC_ROOT / UPLOAD_FILE_PATH），
# 这里不再重复定义，避免出现两份同名不同源的路径。

# 环境配置目录
ENV_DIR = BASE_DIR / "env"

# 初始化脚本
SCRIPT_DIR: Path = BASE_DIR / "app" / "scripts" / "data"

# banner.txt 文件路径
BANNER_FILE = BASE_DIR / "banner.txt"
