import re
import time
import json
import argparse
import threading
import subprocess
import logging
import ctypes  # 用于调用C语言库，这里用来调用 Windows API 检查管理员权限
import sys
import win32gui
import win32con
import win32process
import win32console
from pathlib import Path
from tqdm import tqdm


# --- 权限检查与提权 ---
def is_admin():
    """检查当前脚本是否以管理员权限运行"""
    try:
        return ctypes.windll.shell32.IsUserAnAdmin()
    except Exception:
        return False

# 通过进程ID（PID）获取窗口句柄（HWND）
def get_hwnd_for_pid(pid):
    """根据进程ID查找其主窗口句柄。"""
    def callback(hwnd, hwnds):
        if win32gui.IsWindowVisible(hwnd) and win32gui.IsWindowEnabled(hwnd):
            _, found_pid = win32process.GetWindowThreadProcessId(hwnd)
            if found_pid == pid:
                hwnds.append(hwnd)
        return True
    
    hwnds = []
    win32gui.EnumWindows(callback, hwnds)
    return hwnds[0] if hwnds else None

def get_gpu_utilization():
    """使用 nvidia-smi 获取 GPU 的利用率"""
    try:
        command = [
            'nvidia-smi', 
            '--query-gpu=utilization.gpu', 
            '--format=csv,noheader,nounits'
        ]
        result = subprocess.run(
            command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, 
            text=True, check=True, creationflags=subprocess.CREATE_NO_WINDOW
        )
        utilization = int(result.stdout.strip().split('\n')[0])
        return utilization
    except (subprocess.CalledProcessError, ValueError, IndexError, FileNotFoundError) as e:
        logging.error(f"无法获取 GPU 利用率: {e}")
        return None

def get_video_resolution(file_path):
    """使用 ffprobe 获取视频的分辨率"""
    command = [
        'ffprobe', 
        '-v', 'error', 
        '-select_streams', 'v:0', 
        '-show_entries', 'stream=width,height', 
        '-of', 'json', 
        file_path
    ]
    
    try:
        result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True, creationflags=subprocess.CREATE_NO_WINDOW)
        video_info = json.loads(result.stdout)
        if not video_info.get('streams'):
            logging.warning(f"视频 {file_path} 没有视频流信息。")
            return None, None
        width = video_info['streams'][0]['width']
        height = video_info['streams'][0]['height']
        return width, height
    except (subprocess.CalledProcessError, json.JSONDecodeError, FileNotFoundError) as e:
        logging.warning(f"无法获取视频 {file_path} 的信息：{e}")
        return None, None
    
def get_video_files(directory, min_size, min_height, max_height):
    """获取当前文件夹下所有符合条件的视频文件，并排除已处理过的文件。"""
    directory = Path(directory)
    
    # 1. 初步扫描所有可能的视频文件
    all_potential_files = [p for p in directory.rglob('*') if p.is_file() and p.suffix.lower() in ('.mp4', '.mkv', '.avi', '.mov', '.flv')]
    
    # 2. 预处理：识别已处理文件和需要排除的文件对
    logging.info("开始预扫描和文件配对检查...")
    file_map = {p.stem: p for p in all_potential_files}
    files_to_exclude = set()

    for file_path in all_potential_files:
        if not file_path.stem.endswith('_RealCUGAN'):
            continue

        # 条件1: 排除所有以 _RealCUGAN 结尾的文件
        files_to_exclude.add(file_path)
        
        # 条件2: 检查是否存在对应的源文件，并比较大小（需要大于20%差异）
        original_stem = file_path.stem.removesuffix('_RealCUGAN')
        original_file_path = file_map.get(original_stem)
        
        if original_file_path and original_file_path.suffix == file_path.suffix:
            try:
                processed_size = file_path.stat().st_size
                original_size = original_file_path.stat().st_size
                
                # 计算大小差异百分比
                if processed_size > original_size:
                    files_to_exclude.add(original_file_path)
                    logging.debug(f"排除文件对: '{original_file_path.name}' 和 '{file_path.name}' (因后者更大).")
            except FileNotFoundError:
                continue

    # 3. 从 potential_files 中移除要排除的文件
    potential_files = [p for p in all_potential_files if p not in files_to_exclude]
    
    if not potential_files:
        logging.info("预扫描后，没有需要处理的文件。")
        return []

    logging.info(f"预扫描完成，发现 {len(potential_files)} 个可能需要处理的文件。")

    # 4. 对剩余文件进行大小和分辨率的最终检查
    video_files = []
    for file_path in tqdm(potential_files, desc="扫描视频文件"):
        try:
            if file_path.stat().st_size > min_size:
                width, height = get_video_resolution(file_path)
                if width is None or (min_height <= height <= max_height):
                    video_files.append(file_path)
        except FileNotFoundError:
            logging.warning(f"在检查文件 '{file_path.name}' 时，文件已不存在。")
            continue
            
    return video_files

def update_config(video_file: Path):
    """更新 config.py 文件中的 inp_path 和 opt_path"""
    config_file = 'config.py'
    
    inp_path_str = video_file.as_posix()
    output_filename = video_file.stem + '_RealCUGAN' + video_file.suffix
    opt_path = video_file.with_name(output_filename)
    opt_path_str = opt_path.as_posix()

    try:
        with open(config_file, 'r', encoding='utf-8') as f:
            config = f.read()

        config = re.sub(r"inp_path\s*=\s*r?(['\"])(.*?)\1", f'inp_path = r"{inp_path_str}"', config)
        config = re.sub(r"opt_path\s*=\s*r?(['\"])(.*?)\1", f'opt_path = r"{opt_path_str}"', config)

        with open(config_file, 'w', encoding='utf-8') as f:
            f.write(config)
        logging.debug(f"更新 config.py: inp_path = {inp_path_str}")
    except Exception as e:
        logging.error(f"更新 config.py 失败: {e}")

def simulate_key_press(process_pid):
    """监控GPU利用率，当处理完成后，向指定PID的窗口发送回车键。同时每分钟向主终端发送回车键。"""
    processing_started = False
    last_terminal_key_time = time.time()
    
    time.sleep(3) 
    
    hwnd = get_hwnd_for_pid(process_pid)
    if not hwnd:
        logging.error(f"无法找到 PID 为 {process_pid} 的进程窗口，自动按键功能将失效。")
        return

    logging.debug(f"已成功锁定 PID 为 {process_pid} 的窗口 (HWND: {hwnd})。")

    while True:        
        current_time = time.time()
        # 每分钟向指定PID终端发送三个空格键
        if current_time - last_terminal_key_time >= 60:
            try:                
                # 向子窗口发送三个空格键
                if win32gui.IsWindow(hwnd):
                    for i in range(3):
                        win32gui.PostMessage(hwnd, win32con.WM_KEYDOWN, win32con.VK_SPACE, 0)
                        time.sleep(0.1)
                        win32gui.PostMessage(hwnd, win32con.WM_KEYUP, win32con.VK_SPACE, 0)
                        time.sleep(0.1)
                    logging.debug(f"已向子窗口 (HWND: {hwnd}) 发送三个空格键")
                
                last_terminal_key_time = current_time
            except Exception as e:
                logging.error(f"发送按键失败: {e}")
        
        if not win32gui.IsWindow(hwnd):
            logging.debug("目标窗口已关闭，按键模拟线程退出。")
            break

        gpu_util = get_gpu_utilization()
        if not processing_started:
            if gpu_util is not None and gpu_util > 50:
                processing_started = True
                logging.info("检测到 GPU 负载升高，视频处理已开始...")
        else:
            if gpu_util is not None and gpu_util < 5:
                logging.info("检测到 GPU 负载降低，视频处理已完成。")
                time.sleep(2)
                try:
                    logging.debug(f"向窗口 {hwnd} 发送后台按键。")
                    win32gui.PostMessage(hwnd, win32con.WM_KEYDOWN, win32con.VK_RETURN, 0)
                    time.sleep(0.1)
                    win32gui.PostMessage(hwnd, win32con.WM_KEYUP, win32con.VK_RETURN, 0)
                    logging.info("已发送按键，准备处理下一个任务。")
                except Exception as e:
                    logging.error(f"后台发送按键失败: {e}")
                return
        time.sleep(5)

def run_go_bat():
    """运行 go.bat 文件并模拟按任意键退出"""
    try:
        process = subprocess.Popen(
            ['go.bat'], 
            text=True,
            encoding='utf-8',
            errors='replace',
            creationflags=subprocess.CREATE_NEW_CONSOLE
        )
        
        key_thread = threading.Thread(
            target=simulate_key_press, 
            args=(process.pid,), 
            daemon=True
        )
        key_thread.start()

        process.wait()
        
    except Exception as e:
        logging.error(f"运行 go.bat 失败: {e}")

def main():
    """脚本主逻辑"""
    parser = argparse.ArgumentParser(description="批量处理视频文件，更新 config.py 并运行 go.bat")
    parser.add_argument('video_folder', type=str, help="包含视频文件的文件夹路径")
    parser.add_argument('--min_size', type=int, default=10 * 1024 * 1024, help="最小文件大小 (默认 10MB)")
    parser.add_argument('--min_height', type=int, default=480, help="视频最小高度 (默认 480p)")
    parser.add_argument('--max_height', type=int, default=1080, help="视频最大高度 (默认 1080p)")
    parser.add_argument(
        '--log_level', 
        type=str, 
        default='INFO', 
        choices=['DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL'],
        help="设置日志级别 (默认: INFO)"
    )
    args = parser.parse_args()

    log_level = getattr(logging, args.log_level.upper(), logging.INFO)
    logging.basicConfig(
        level=log_level,
        format='%(asctime)s - %(levelname)s - %(message)s',
        handlers=[
            logging.FileHandler("batch.log", encoding='utf-8', mode='w'),
            logging.StreamHandler()
        ]
    )

    logging.info("脚本开始运行。")
    video_files = get_video_files(args.video_folder, args.min_size, args.min_height, args.max_height)

    if not video_files:
        logging.info("没有找到符合条件的视频文件。")  
        return

    logging.info(f"共找到 {len(video_files)} 个符合条件的视频文件。")
    
    # --- 新增：使用 tqdm 包装迭代器以显示总进度条 ---
    for video_file in tqdm(video_files, desc="总处理进度", unit="个文件", ncols=100):
        logging.info(f"--- 开始处理: {video_file.name} ---")
        update_config(video_file)
        run_go_bat()
        logging.info(f"--- 完成处理: {video_file.name} ---")
    
    logging.info("所有任务已完成。")

if __name__ == "__main__":
    if is_admin():
        main()
    else:
        print("需要管理员权限来发送后台按键，正在尝试以管理员身份重新启动...")
        ctypes.windll.shell32.ShellExecuteW(
            None, 
            "runas", 
            sys.executable, 
            " ".join(sys.argv), 
            None, 
            1
        )
        sys.exit()
