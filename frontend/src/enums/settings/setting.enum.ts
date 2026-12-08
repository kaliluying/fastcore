/**
 * 页面切换动画枚举
 */
export const enum PageSwitchingAnimationEnum {
  /**
   * 无动画
   */
  NONE = "none",
  /**
   * 淡入淡出
   */
  FADE = "fade",
  /**
   * 平滑切换
   */
  FADE_SLIDE = "fade-slide",
  /**
   * 缩放切换
   */
  FADE_SCALE = "fade-scale",
  /**
   * 左右滑动
   */
  SLIDE_LEFT_RIGHT = "slide-left-right",
  /**
   * 缩放进出
   */
  ZOOM_IN_OUT = "zoom-in-out",
  /**
   * 上下滑动
   */
  SLIDE_UP_DOWN = "slide-up-down",
  /**
   * 弹性效果
   */
  BOUNCE = "bounce",
}
