import re
import json
import argparse
import subprocess
import logging
import sys
from pathlib import Path
from tqdm import tqdm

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
        result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True)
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

def run_inference():
    """运行 inference_video.py 脚本"""
    try:
        result = subprocess.run(
            [sys.executable, 'inference_video.py'], 
            text=True,
            encoding='utf-8',
            errors='replace'
        )
        
        if result.returncode != 0:
            logging.warning(f"推理脚本以返回码 {result.returncode} 退出")
        
    except Exception as e:
        logging.error(f"运行推理脚本失败: {e}")

def main():
    """脚本主逻辑"""
    parser = argparse.ArgumentParser(description="批量处理视频文件，更新 config.py 并运行 inference_video.py")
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
        run_inference()
        logging.info(f"--- 完成处理: {video_file.name} ---")
    
    logging.info("所有任务已完成。")

if __name__ == "__main__":
    main()
