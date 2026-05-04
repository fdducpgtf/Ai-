"""
AI全自动评卷系统 - 修复版本
修复了原代码中的所有隐患和问题
"""

import tkinter as tk
from tkinter import ttk, messagebox
from PIL import Image, ImageGrab
import base64
import os
import io
import pyautogui
import win32gui
import re
import threading
import logging
import time
from typing import Optional, Tuple, List, Any
from openai import OpenAI
from openai.types.chat import ChatCompletion
import traceback


# 配置日志
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('ai_grading.log', encoding='utf-8'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)


class ValidationError(Exception):
    """输入验证错误"""
    pass


class APIError(Exception):
    """API调用错误"""
    pass


class ResourceError(Exception):
    """资源管理错误"""
    pass


class AnswerScorerApp:
    """
    AI全自动评卷应用程序
    支持截图识别、AI评分、自动输入分数
    """
    
    # 常量定义
    MIN_DELAY = 1.0
    MAX_DELAY = 60.0
    DEFAULT_DELAY = 3.0
    MIN_ANSWER_LENGTH = 1
    MAX_ANSWER_LENGTH = 10000
    SCREENSHOT_RETRY_COUNT = 3
    SCREENSHOT_RETRY_DELAY = 0.5
    API_TIMEOUT = 30.0
    API_RETRY_COUNT = 2
    API_RETRY_DELAY = 1.0
    
    def __init__(self, root: tk.Tk):
        """
        初始化应用程序
        
        Args:
            root: Tkinter根窗口
        """
        self.root = root
        self.root.title("AI全自动评卷——可随时中止！")
        self.root.geometry("650x620")
        self.root.resizable(False, False)
        
        # 核心状态
        self.screenshot_image: Optional[Image.Image] = None
        self.is_running: bool = False
        self.fixed_region: Optional[Tuple[int, int, int, int]] = None
        self.auto_close_delay: float = self.DEFAULT_DELAY
        self.current_result: str = ""
        self.temp_win: Optional[tk.Toplevel] = None
        self.float_win: Optional[tk.Toplevel] = None
        self.overlay: Optional[tk.Toplevel] = None
        self.canvas: Optional[tk.Canvas] = None
        self.start_x: Optional[int] = None
        self.start_y: Optional[int] = None
        self.rect: Optional[int] = None
        
        # 线程安全锁
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        
        # 创建UI组件
        self.create_widgets()
        
        # 初始化AI客户端
        self.client = self.init_doubao_client()
        
        # 注册关闭事件
        self.root.protocol("WM_DELETE_WINDOW", self.on_closing)
        
        logger.info("应用程序初始化完成")
    
    def init_doubao_client(self) -> Optional[OpenAI]:
        """
        初始化AI客户端
        
        Returns:
            OpenAI客户端实例，失败返回None
        """
        try:
            # 检查环境变量
            api_key = os.getenv("XIAOMI_API_KEY")
            base_url = os.getenv("XIAOMI_API_BASE_URL")
            
            if not api_key:
                error_msg = "未找到环境变量 XIAOMI_API_KEY，请先设置API密钥"
                logger.error(error_msg)
                messagebox.showerror("初始化失败", error_msg)
                return None
            
            if not base_url:
                error_msg = "未找到环境变量 XIAOMI_API_BASE_URL，请先设置API基础URL"
                logger.error(error_msg)
                messagebox.showerror("初始化失败", error_msg)
                return None
            
            # 创建客户端
            client = OpenAI(
                api_key=api_key,
                base_url=base_url,
                timeout=self.API_TIMEOUT
            )
            
            logger.info("AI客户端初始化成功")
            return client
            
        except Exception as e:
            error_msg = f"AI模型初始化失败：{str(e)}"
            logger.error(f"{error_msg}\n{traceback.format_exc()}")
            messagebox.showerror("初始化失败", error_msg)
            return None
    
    def create_widgets(self) -> None:
        """创建UI组件"""
        try:
            # ===================== 参考答案（带滚动） =====================
            ttk.Label(self.root, text="【参考答案】", font=("微软雅黑", 11, "bold")).pack(pady=(10, 2))
            ref_frame = ttk.Frame(self.root)
            ref_frame.pack(pady=2, padx=15, fill=tk.X)
            
            ref_scroll = ttk.Scrollbar(ref_frame)
            ref_scroll.pack(side=tk.RIGHT, fill=tk.Y)
            
            self.answer_text = tk.Text(
                ref_frame, height=5, width=80, 
                font=("微软雅黑", 10), 
                yscrollcommand=ref_scroll.set
            )
            self.answer_text.pack(side=tk.LEFT, fill=tk.BOTH)
            ref_scroll.config(command=self.answer_text.yview)
            self.answer_text.insert(tk.END, "请输入题目参考答案...")
            
            # ===================== 评分标准（带滚动） =====================
            ttk.Label(self.root, text="【评分标准】", font=("微软雅黑", 11, "bold")).pack(pady=(8, 2))
            rule_frame = ttk.Frame(self.root)
            rule_frame.pack(pady=2, padx=15, fill=tk.X)
            
            rule_scroll = ttk.Scrollbar(rule_frame)
            rule_scroll.pack(side=tk.RIGHT, fill=tk.Y)
            
            self.rule_text = tk.Text(
                rule_frame, height=5, width=80, 
                font=("微软雅黑", 10), 
                yscrollcommand=rule_scroll.set
            )
            self.rule_text.pack(side=tk.LEFT, fill=tk.BOTH)
            rule_scroll.config(command=self.rule_text.yview)
            self.rule_text.insert(tk.END, "例：满分10分，关键点1占3分，关键点2占3分，关键点3占4分")
            
            # ===================== 评分弹窗时间设置 =====================
            time_frame = ttk.Frame(self.root)
            time_frame.pack(pady=5)
            ttk.Label(time_frame, text="评分弹窗显示时间：", font=("微软雅黑", 10)).pack(side=tk.LEFT, padx=5)
            self.delay_var = tk.StringVar(value="3")
            time_entry = ttk.Entry(time_frame, textvariable=self.delay_var, width=5, font=("微软雅黑", 10))
            time_entry.pack(side=tk.LEFT, padx=5)
            ttk.Label(time_frame, text="秒", font=("微软雅黑", 10)).pack(side=tk.LEFT)
            
            # ===================== 按钮区 =====================
            btn_frame = ttk.Frame(self.root)
            btn_frame.pack(pady=12)
            
            self.start_btn = ttk.Button(
                btn_frame, 
                text="▶️ 开始全自动截图评分循环", 
                command=self.start_loop_scoring, 
                width=28
            )
            self.start_btn.grid(row=0, column=0, padx=12)
            
            self.stop_btn = ttk.Button(
                btn_frame, 
                text="⏹️ 停止截图评分", 
                command=self.stop_loop_scoring, 
                state=tk.DISABLED, 
                width=28
            )
            self.stop_btn.grid(row=0, column=1, padx=12)
            
            # ===================== 运行状态文本框 =====================
            ttk.Label(self.root, text="【程序运行状态】", font=("微软雅黑", 11, "bold")).pack(pady=(8, 2))
            status_frame = ttk.Frame(self.root)
            status_frame.pack(pady=2, padx=15, fill=tk.X, expand=True)
            
            status_scroll = ttk.Scrollbar(status_frame)
            status_scroll.pack(side=tk.RIGHT, fill=tk.Y)
            
            self.status_text = tk.Text(
                status_frame, height=6, width=80, 
                font=("微软雅黑", 10), 
                yscrollcommand=status_scroll.set
            )
            self.status_text.pack(side=tk.LEFT, fill=tk.BOTH)
            status_scroll.config(command=self.status_text.yview)
            self.status_text.insert(tk.END, "⏸️ 程序已启动，等待操作...\n")
            self.status_text.config(state=tk.DISABLED)
            
            logger.info("UI组件创建完成")
            
        except Exception as e:
            error_msg = f"创建UI组件失败：{str(e)}"
            logger.error(f"{error_msg}\n{traceback.format_exc()}")
            messagebox.showerror("错误", error_msg)
    
    def log(self, msg: str) -> None:
        """
        记录日志到状态框
        
        Args:
            msg: 日志消息
        """
        try:
            if hasattr(self, 'status_text') and self.status_text:
                self.status_text.config(state=tk.NORMAL)
                self.status_text.insert(tk.END, f"{msg}\n")
                self.status_text.see(tk.END)
                self.status_text.config(state=tk.DISABLED)
            
            # 同时记录到文件日志
            logger.info(msg)
            
        except Exception as e:
            logger.error(f"日志记录失败：{str(e)}")
    
    def create_float_button(self) -> None:
        """创建悬浮停止按钮"""
        try:
            # 清理旧按钮
            if self.float_win and self.float_win.winfo_exists():
                self.float_win.destroy()
                self.float_win = None
        except Exception as e:
            logger.warning(f"清理悬浮按钮失败：{str(e)}")
        
        try:
            self.float_win = tk.Toplevel(self.root)
            self.float_win.overrideredirect(True)
            self.float_win.attributes('-topmost', True)
            self.float_win.attributes('-alpha', 0.98)
            self.float_win.geometry("75x35")
            self.float_win.config(bg="#ff3333")
            
            # 屏幕位置
            sw = self.float_win.winfo_screenwidth()
            sh = self.float_win.winfo_screenheight()
            x = sw - 85
            y = sh - 100
            self.float_win.geometry(f"75x35+{x}+{y}")
            
            btn = tk.Button(
                self.float_win, 
                text="⏹️ 停止", 
                font=("微软雅黑", 10, "bold"),
                bg="#ff3333", 
                fg="white", 
                bd=0,
                activebackground="#cc0000", 
                activeforeground="white",
                command=self.force_stop_all
            )
            btn.pack(fill=tk.BOTH, expand=True)
            
            # 绑定拖动事件
            self.float_win.bind('<Button-1>', self.on_drag_start)
            self.float_win.bind('<B1-Motion>', self.on_drag_move)
            
            logger.info("悬浮按钮创建成功")
            
        except Exception as e:
            error_msg = f"创建悬浮按钮失败：{str(e)}"
            logger.error(f"{error_msg}\n{traceback.format_exc()}")
            self.log(f"⚠️ {error_msg}")
    
    def on_drag_start(self, event: tk.Event) -> None:
        """
        开始拖动
        
        Args:
            event: 鼠标事件
        """
        try:
            if self.float_win:
                self.float_win._drag_x = event.x
                self.float_win._drag_y = event.y
        except Exception as e:
            logger.warning(f"拖动开始失败：{str(e)}")
    
    def on_drag_move(self, event: tk.Event) -> None:
        """
        拖动移动
        
        Args:
            event: 鼠标事件
        """
        try:
            if self.float_win and hasattr(self.float_win, '_drag_x'):
                dx = event.x - self.float_win._drag_x
                dy = event.y - self.float_win._drag_y
                x = self.float_win.winfo_x() + dx
                y = self.float_win.winfo_y() + dy
                self.float_win.geometry(f"+{x}+{y}")
        except Exception as e:
            logger.warning(f"拖动移动失败：{str(e)}")
    
    def force_stop_all(self) -> None:
        """强制停止所有操作"""
        try:
            self.is_running = False
            self._stop_event.set()
            
            # 清理悬浮按钮
            try:
                if self.float_win and self.float_win.winfo_exists():
                    self.float_win.destroy()
                    self.float_win = None
            except Exception as e:
                logger.warning(f"清理悬浮按钮失败：{str(e)}")
            
            # 清理临时窗口
            try:
                if self.temp_win and self.temp_win.winfo_exists():
                    self.temp_win.destroy()
                    self.temp_win = None
            except Exception as e:
                logger.warning(f"清理临时窗口失败：{str(e)}")
            
            # 清理覆盖层
            try:
                if self.overlay and self.overlay.winfo_exists():
                    self.overlay.destroy()
                    self.overlay = None
            except Exception as e:
                logger.warning(f"清理覆盖层失败：{str(e)}")
            
            # 恢复主窗口
            try:
                self.root.after(0, self.root.deiconify)
                self.root.after(0, self.root.lift)
            except Exception as e:
                logger.warning(f"恢复主窗口失败：{str(e)}")
            
            # 更新按钮状态
            try:
                self.start_btn.config(state=tk.NORMAL)
                self.stop_btn.config(state=tk.DISABLED)
            except Exception as e:
                logger.warning(f"更新按钮状态失败：{str(e)}")
            
            self.log("⏹️ 已强制停止所有评分循环")
            logger.info("强制停止所有操作完成")
            
        except Exception as e:
            error_msg = f"强制停止失败：{str(e)}"
            logger.error(f"{error_msg}\n{traceback.format_exc()}")
    
    def validate_inputs(self) -> bool:
        """
        验证输入数据
        
        Returns:
            验证是否通过
        """
        try:
            # 验证延迟时间
            try:
                delay = float(self.delay_var.get())
                if delay < self.MIN_DELAY or delay > self.MAX_DELAY:
                    messagebox.showwarning(
                        "输入验证", 
                        f"弹窗显示时间必须在 {self.MIN_DELAY} 到 {self.MAX_DELAY} 秒之间"
                    )
                    return False
                self.auto_close_delay = delay
            except ValueError:
                messagebox.showwarning("输入验证", "弹窗显示时间必须是数字")
                return False
            
            # 验证参考答案
            answer_text = self.answer_text.get("1.0", tk.END).strip()
            if not answer_text:
                messagebox.showwarning("输入验证", "请输入参考答案！")
                return False
            
            if len(answer_text) < self.MIN_ANSWER_LENGTH:
                messagebox.showwarning("输入验证", "参考答案内容过短！")
                return False
            
            if len(answer_text) > self.MAX_ANSWER_LENGTH:
                messagebox.showwarning("输入验证", "参考答案内容过长！")
                return False
            
            # 验证评分标准
            rule_text = self.rule_text.get("1.0", tk.END).strip()
            if not rule_text:
                messagebox.showwarning("输入验证", "请输入评分标准！")
                return False
            
            if len(rule_text) < self.MIN_ANSWER_LENGTH:
                messagebox.showwarning("输入验证", "评分标准内容过短！")
                return False
            
            if len(rule_text) > self.MAX_ANSWER_LENGTH:
                messagebox.showwarning("输入验证", "评分标准内容过长！")
                return False
            
            # 验证AI客户端
            if not self.client:
                messagebox.showerror("错误", "AI客户端未初始化！")
                return False
            
            logger.info("输入验证通过")
            return True
            
        except Exception as e:
            error_msg = f"输入验证失败：{str(e)}"
            logger.error(f"{error_msg}\n{traceback.format_exc()}")
            messagebox.showerror("错误", error_msg)
            return False
    
    def start_loop_scoring(self) -> None:
        """开始评分循环"""
        try:
            # 验证输入
            if not self.validate_inputs():
                return
            
            # 确认开始
            if not messagebox.askyesno(
                "确认开始", 
                "即将开始全自动评分循环，是否继续？\n\n"
                "注意：程序将自动截图并评分，请确保：\n"
                "1. 已正确设置参考答案和评分标准\n"
                "2. 准备好需要评分的界面\n"
                "3. 程序会自动输入分数"
            ):
                return
            
            self.is_running = True
            self._stop_event.clear()
            
            # 更新UI状态
            self.start_btn.config(state=tk.DISABLED)
            self.stop_btn.config(state=tk.NORMAL)
            
            self.log("▶️ 开始全自动评分循环")
            self.log(f"⏱️ 弹窗显示时间：{self.auto_close_delay}秒")
            
            # 创建悬浮按钮
            self.create_float_button()
            
            # 隐藏主窗口
            self.root.withdraw()
            
            # 开始截图区域选择或直接截图
            if self.fixed_region is None:
                self.root.after(500, self.start_region_screenshot)
            else:
                self.root.after(500, self.auto_capture_fixed_region)
            
            logger.info("评分循环启动成功")
            
        except Exception as e:
            error_msg = f"启动评分循环失败：{str(e)}"
            logger.error(f"{error_msg}\n{traceback.format_exc()}")
            self.log(f"❌ {error_msg}")
            messagebox.showerror("错误", error_msg)
            self.force_stop_all()
    
    def stop_loop_scoring(self) -> None:
        """停止评分循环"""
        try:
            self.force_stop_all()
            logger.info("评分循环停止成功")
        except Exception as e:
            error_msg = f"停止评分循环失败：{str(e)}"
            logger.error(f"{error_msg}\n{traceback.format_exc()}")
    
    def start_region_screenshot(self) -> None:
        """开始区域截图选择"""
        if not self.is_running:
            return
        
        try:
            # 创建全屏覆盖层
            self.overlay = tk.Toplevel()
            self.overlay.attributes('-fullscreen', True)
            self.overlay.attributes('-alpha', 0.3)
            self.overlay.attributes('-topmost', True)
            self.overlay.configure(bg='black')
            
            # 初始化状态
            self.start_x = self.start_y = self.rect = None
            
            # 创建画布
            self.canvas = tk.Canvas(self.overlay, bg='black', highlightthickness=0)
            self.canvas.pack(fill=tk.BOTH, expand=True)
            
            # 绑定鼠标事件
            self.canvas.bind('<ButtonPress-1>', self.on_press)
            self.canvas.bind('<B1-Motion>', self.on_drag)
            self.canvas.bind('<ButtonRelease-1>', self.on_first_release)
            
            # 绑定ESC键退出
            self.overlay.bind('<Escape>', lambda e: self.force_stop_all())
            
            self.log("🎯 请用鼠标选择截图区域（按ESC取消）")
            logger.info("区域截图选择界面已显示")
            
        except Exception as e:
            error_msg = f"启动区域截图选择失败：{str(e)}"
            logger.error(f"{error_msg}\n{traceback.format_exc()}")
            self.log(f"❌ {error_msg}")
            self.force_stop_all()
    
    def on_press(self, event: tk.Event) -> None:
        """
        鼠标按下事件
        
        Args:
            event: 鼠标事件
        """
        try:
            self.start_x, self.start_y = event.x, event.y
        except Exception as e:
            logger.warning(f"鼠标按下事件处理失败：{str(e)}")
    
    def on_drag(self, event: tk.Event) -> None:
        """
        鼠标拖动事件
        
        Args:
            event: 鼠标事件
        """
        try:
            if self.canvas and self.start_x is not None:
                if self.rect:
                    self.canvas.delete(self.rect)
                self.rect = self.canvas.create_rectangle(
                    self.start_x, self.start_y, 
                    event.x, event.y, 
                    outline='red', width=2
                )
        except Exception as e:
            logger.warning(f"鼠标拖动事件处理失败：{str(e)}")
    
    def on_first_release(self, event: tk.Event) -> None:
        """
        鼠标释放事件
        
        Args:
            event: 鼠标事件
        """
        if not self.is_running:
            return
        
        try:
            # 计算真实屏幕坐标
            sx = self.overlay.winfo_rootx() + self.start_x
            sy = self.overlay.winfo_rooty() + self.start_y
            ex = self.overlay.winfo_rootx() + event.x
            ey = self.overlay.winfo_rooty() + event.y
            
            x1 = min(sx, ex)
            y1 = min(sy, ey)
            x2 = max(sx, ex)
            y2 = max(sy, ey)
            
            # 验证区域有效性
            width = x2 - x1
            height = y2 - y1
            
            if width < 10 or height < 10:
                messagebox.showwarning("区域无效", "选择的区域太小，请重新选择！")
                return
            
            if width > 3000 or height > 3000:
                messagebox.showwarning("区域过大", "选择的区域太大，请重新选择！")
                return
            
            # 销毁覆盖层
            if self.overlay:
                self.overlay.destroy()
                self.overlay = None
            
            # 保存区域
            self.fixed_region = (x1, y1, x2, y2)
            self.log(f"✅ 已设置截图区域：{width}x{height}")
            logger.info(f"截图区域设置成功：{self.fixed_region}")
            
            # 截图并评分
            self.screenshot_image = self.safe_screenshot()
            if self.screenshot_image:
                self.auto_score()
            else:
                self.log("❌ 截图失败，请重试")
                self.force_stop_all()
            
        except Exception as e:
            error_msg = f"区域选择处理失败：{str(e)}"
            logger.error(f"{error_msg}\n{traceback.format_exc()}")
            self.log(f"❌ {error_msg}")
            self.force_stop_all()
    
    def safe_screenshot(self) -> Optional[Image.Image]:
        """
        安全截图，带重试机制
        
        Returns:
            截图图像，失败返回None
        """
        for attempt in range(self.SCREENSHOT_RETRY_COUNT):
            try:
                if not self.fixed_region:
                    return None
                
                screenshot = ImageGrab.grab(bbox=self.fixed_region)
                
                # 验证截图有效性
                if screenshot.size[0] == 0 or screenshot.size[1] == 0:
                    raise ValueError("截图尺寸为0")
                
                return screenshot
                
            except Exception as e:
                logger.warning(f"截图尝试 {attempt + 1}/{self.SCREENSHOT_RETRY_COUNT} 失败：{str(e)}")
                
                if attempt < self.SCREENSHOT_RETRY_COUNT - 1:
                    time.sleep(self.SCREENSHOT_RETRY_DELAY)
                else:
                    error_msg = f"截图失败，已重试{self.SCREENSHOT_RETRY_COUNT}次：{str(e)}"
                    logger.error(error_msg)
                    return None
        
        return None
    
    def auto_capture_fixed_region(self) -> None:
        """自动截图固定区域"""
        if not self.is_running:
            return
        
        try:
            self.screenshot_image = self.safe_screenshot()
            if self.screenshot_image:
                self.auto_score()
            else:
                self.log("❌ 截图失败，停止评分")
                self.force_stop_all()
                
        except Exception as e:
            error_msg = f"自动截图失败：{str(e)}"
            logger.error(f"{error_msg}\n{traceback.format_exc()}")
            self.log(f"❌ {error_msg}")
            self.force_stop_all()
    
    def image_to_base64(self, image: Image.Image) -> str:
        """
        将图像转换为base64编码
        
        Args:
            image: PIL图像
            
        Returns:
            base64编码字符串
        """
        try:
            buf = io.BytesIO()
            image.save(buf, format='PNG')
            return base64.b64encode(buf.getvalue()).decode('utf-8')
        except Exception as e:
            error_msg = f"图像编码失败：{str(e)}"
            logger.error(f"{error_msg}\n{traceback.format_exc()}")
            raise APIError(error_msg)
    
    def auto_score(self) -> None:
        """自动评分"""
        if not self.is_running:
            return
        
        try:
            # 获取参考答案和评分标准
            ref = self.answer_text.get("1.0", tk.END).strip()
            rule = self.rule_text.get("1.0", tk.END).strip()
            
            # 验证图像
            if not self.screenshot_image:
                raise ValueError("没有可用的截图")
            
            # 转换图像为base64
            img64 = self.image_to_base64(self.screenshot_image)
            
            # 构建提示词
            prompt = f"""你是专业阅卷老师。
【参考答案】{ref}
【评分标准】{rule}
【用户答案】图片内容
只返回得分+简短说明，简洁，不要多余内容。"""
            
            self.log("🤖 正在调用AI评分...")
            
            # 调用AI API（带重试）
            result = self.call_ai_api(prompt, img64)
            
            if result:
                self.current_result = result
                self.log(f"✅ AI评分完成：{result[:50]}...")
                self.show_auto_close_result()
            else:
                self.log("❌ AI评分失败")
                self.force_stop_all()
                
        except Exception as e:
            error_msg = f"自动评分失败：{str(e)}"
            logger.error(f"{error_msg}\n{traceback.format_exc()}")
            self.log(f"❌ {error_msg}")
            self.force_stop_all()
    
    def call_ai_api(self, prompt: str, image_base64: str) -> Optional[str]:
        """
        调用AI API（带重试机制）
        
        Args:
            prompt: 提示词
            image_base64: 图像base64编码
            
        Returns:
            API响应内容，失败返回None
        """
        if not self.client:
            logger.error("AI客户端未初始化")
            return None
        
        model_name = os.getenv("XIAOMI_MODEL_NAME")
        if not model_name:
            logger.error("未找到环境变量 XIAOMI_MODEL_NAME")
            return None
        
        for attempt in range(self.API_RETRY_COUNT):
            try:
                response: ChatCompletion = self.client.chat.completions.create(
                    model=model_name,
                    messages=[{
                        "role": "user",
                        "content": [
                            {"type": "text", "text": prompt},
                            {
                                "type": "image_url",
                                "image_url": {
                                    "url": f"data:image/png;base64,{image_base64}"
                                }
                            }
                        ]
                    }],
                    temperature=0.1,
                    timeout=self.API_TIMEOUT
                )
                
                if response.choices and len(response.choices) > 0:
                    content = response.choices[0].message.content
                    if content:
                        return content.strip()
                
                raise APIError("API返回空响应")
                
            except Exception as e:
                logger.warning(f"API调用尝试 {attempt + 1}/{self.API_RETRY_COUNT} 失败：{str(e)}")
                
                if attempt < self.API_RETRY_COUNT - 1:
                    time.sleep(self.API_RETRY_DELAY)
                else:
                    error_msg = f"API调用失败，已重试{self.API_RETRY_COUNT}次：{str(e)}"
                    logger.error(error_msg)
                    return None
        
        return None
    
    def show_auto_close_result(self) -> None:
        """显示自动关闭的结果窗口"""
        if not self.is_running:
            return
        
        try:
            delay = self.auto_close_delay
            
            # 创建结果窗口
            self.temp_win = tk.Toplevel(self.root)
            self.temp_win.title("🏆 评分结果")
            self.temp_win.geometry("450x250")
            self.temp_win.resizable(False, False)
            self.temp_win.attributes('-topmost', True)
            
            # 标题
            ttk.Label(
                self.temp_win, 
                text="评分结果", 
                font=("微软雅黑", 14, "bold")
            ).pack(pady=10)
            
            # 结果文本框
            result_frame = ttk.Frame(self.temp_win)
            result_frame.pack(pady=5, fill=tk.X, padx=20)
            
            scrollbar = ttk.Scrollbar(result_frame)
            scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
            
            result_text = tk.Text(
                result_frame, height=6, width=50, 
                font=("微软雅黑", 12), 
                yscrollcommand=scrollbar.set
            )
            result_text.pack(side=tk.LEFT, fill=tk.BOTH)
            scrollbar.config(command=result_text.yview)
            result_text.insert(tk.END, self.current_result)
            result_text.config(state=tk.DISABLED)
            
            # 倒计时标签
            self.countdown_label = ttk.Label(
                self.temp_win, 
                text=f"{delay} 秒后自动关闭并自动输入", 
                font=("微软雅黑", 10)
            )
            self.countdown_label.pack(pady=10)
            
            # 启动倒计时
            self.remaining_time = int(delay)
            self.update_countdown()
            
            # 设置自动关闭
            self.temp_win.after(int(delay * 1000), self.auto_close_and_input)
            
            logger.info(f"结果窗口显示，{delay}秒后自动关闭")
            
        except Exception as e:
            error_msg = f"显示结果窗口失败：{str(e)}"
            logger.error(f"{error_msg}\n{traceback.format_exc()}")
            self.log(f"❌ {error_msg}")
            self.force_stop_all()
    
    def update_countdown(self) -> None:
        """更新倒计时显示"""
        try:
            if hasattr(self, 'remaining_time') and self.remaining_time > 0:
                if hasattr(self, 'countdown_label') and self.countdown_label:
                    self.countdown_label.config(text=f"{self.remaining_time} 秒后自动关闭并自动输入")
                self.remaining_time -= 1
                if self.temp_win and self.temp_win.winfo_exists():
                    self.temp_win.after(1000, self.update_countdown)
        except Exception as e:
            logger.warning(f"更新倒计时失败：{str(e)}")
    
    def auto_close_and_input(self) -> None:
        """自动关闭窗口并输入分数"""
        if not self.is_running:
            return
        
        try:
            # 关闭结果窗口
            if self.temp_win and self.temp_win.winfo_exists():
                self.temp_win.destroy()
                self.temp_win = None
            
            # 获取有效的顶层窗口
            def get_valid_top_window() -> Optional[int]:
                try:
                    hwnd = win32gui.GetForegroundWindow()
                    if hwnd:
                        title = win32gui.GetWindowText(hwnd)
                        if "AI全自动评卷" not in title:
                            return hwnd
                except Exception as e:
                    logger.warning(f"获取顶层窗口失败：{str(e)}")
                return None
            
            # 尝试激活窗口并输入
            top_hwnd = get_valid_top_window()
            if top_hwnd:
                try:
                    win32gui.SetForegroundWindow(top_hwnd)
                    self.root.after(200, lambda: self.do_type_score())
                except Exception as e:
                    logger.warning(f"激活窗口失败：{str(e)}")
                    self.root.after(600, self.auto_capture_fixed_region)
            else:
                self.root.after(600, self.auto_capture_fixed_region)
                
        except Exception as e:
            error_msg = f"自动关闭和输入失败：{str(e)}"
            logger.error(f"{error_msg}\n{traceback.format_exc()}")
            self.log(f"❌ {error_msg}")
            self.root.after(600, self.auto_capture_fixed_region)
    
    def do_type_score(self) -> None:
        """输入分数"""
        if not self.is_running:
            return
        
        try:
            # 从结果中提取分数
            score_num = re.findall(r'\d+', self.current_result)
            final_score = score_num[0] if score_num else ""
            
            if final_score:
                # 输入分数
                pyautogui.typewrite(final_score, interval=0.05)
                pyautogui.press("enter")
                self.log(f"✅ 已自动输入分数：{final_score}")
                logger.info(f"成功输入分数：{final_score}")
            else:
                self.log("⚠️ 未从结果中提取到分数")
                logger.warning(f"未从结果中提取到分数：{self.current_result}")
            
        except Exception as e:
            error_msg = f"输入分数失败：{str(e)}"
            logger.error(f"{error_msg}\n{traceback.format_exc()}")
            self.log(f"❌ {error_msg}")
        
        # 继续下一轮
        self.root.after(600, self.auto_capture_fixed_region)
    
    def on_closing(self) -> None:
        """窗口关闭事件处理"""
        try:
            logger.info("应用程序正在关闭...")
            
            # 停止所有操作
            self.force_stop_all()
            
            # 销毁窗口
            self.root.quit()
            self.root.destroy()
            
            logger.info("应用程序已关闭")
            
        except Exception as e:
            error_msg = f"关闭应用程序失败：{str(e)}"
            logger.error(f"{error_msg}\n{traceback.format_exc()}")
            # 强制退出
            import sys
            sys.exit(1)


def main():
    """主函数"""
    try:
        logger.info("启动AI全自动评卷系统")
        
        root = tk.Tk()
        app = AnswerScorerApp(root)
        
        # 启动主循环
        root.mainloop()
        
        logger.info("应用程序正常退出")
        
    except Exception as e:
        error_msg = f"应用程序启动失败：{str(e)}"
        logger.error(f"{error_msg}\n{traceback.format_exc()}")
        messagebox.showerror("错误", error_msg)
        import sys
        sys.exit(1)


if __name__ == "__main__":
    main()