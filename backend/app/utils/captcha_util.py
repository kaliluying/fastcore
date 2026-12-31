import base64
import random
from collections.abc import Callable
from functools import lru_cache
from io import BytesIO
from typing import TypedDict

from PIL import Image, ImageDraw, ImageFont

from app.config.setting import settings


class _DifficultyConfig(TypedDict):
    num_range: tuple[int, int]
    operators: list[str]


@lru_cache(maxsize=8)
def _load_captcha_font(font_path: str, font_size: int) -> ImageFont.FreeTypeFont:
    """缓存验证码字体对象，避免每次请求重复读盘与解析 TTF。"""
    return ImageFont.truetype(font=font_path, size=font_size)


class CaptchaUtil:
    """验证码工具类。"""

    @classmethod
    def captcha_arithmetic(cls, difficulty: str = "medium") -> tuple[str, int]:
        """创建算术验证码图片（加减乘运算）；浅色底、居中算式，无旋转与干扰线/噪点。

        Args:
            difficulty (str): 难度级别（easy / medium / hard），控制数字范围与可用运算符。

        Returns:
            tuple[str, int]: base64 编码的 PNG 图片字符串与正确答案（整数）。
        """
        difficulty_config: dict[str, _DifficultyConfig] = {
            "easy": {"num_range": (1, 9), "operators": ["+", "-"]},
            "medium": {"num_range": (1, 15), "operators": ["+", "-", "*"]},
            "hard": {"num_range": (1, 20), "operators": ["+", "-", "*"]},
        }
        config = difficulty_config.get(difficulty, difficulty_config["medium"])

        operators = config["operators"]
        operator = random.choice(operators)
        num_range = config["num_range"]

        if operator == "-":
            num1 = random.randint(num_range[0] + 5, num_range[1])
            num2 = random.randint(num_range[0], num1 - 1)
        elif operator == "*":
            num1 = random.randint(num_range[0], min(10, num_range[1]))
            num2 = random.randint(num_range[0], min(10, num_range[1]))
        else:
            num1 = random.randint(num_range[0], num_range[1])
            num2 = random.randint(num_range[0], num_range[1])

        result_map: dict[str, Callable[[int, int], int]] = {
            "+": lambda x, y: x + y,
            "-": lambda x, y: x - y,
            "*": lambda x, y: x * y,
        }
        captcha_value = result_map[operator](num1, num2)

        width, height = 160, 60
        image = Image.new("RGB", (width, height), color=(248, 249, 250))
        draw = ImageDraw.Draw(image)

        font = _load_captcha_font(settings.CAPTCHA_FONT_PATH, settings.CAPTCHA_FONT_SIZE)

        text = f"{num1} {operator} {num2} = ?"
        tb = draw.textbbox((0, 0), text, font=font)
        tw, th = tb[2] - tb[0], tb[3] - tb[1]
        x = (width - tw) // 2
        y = (height - th) // 2 - tb[1]
        draw.text((x, y), text, fill=(55, 65, 81), font=font)

        buffer = BytesIO()
        image.save(buffer, format="PNG", compress_level=1)
        base64_string = base64.b64encode(buffer.getvalue()).decode()

        return base64_string, captcha_value
