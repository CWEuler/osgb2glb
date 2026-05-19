#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
OSGB 到 GLB 批量转换脚本

转换流程：
1. osgconv 将 OSGB 转为 OBJ + MTL
2. osgconv 将 OSGB 转为 OSGT（文本格式，用于提取嵌入纹理）
3. 解析 OSGT 中的 base64 纹理数据，用 Pillow 保存为 PNG
4. 更新 MTL 文件中的纹理路径引用
5. obj2gltf 将 OBJ 转为 GLB

依赖：
- OpenSceneGraph osgconv（已安装在 OSG_BIN_DIR）
- Python 3.10+ with Pillow
- Node.js with obj2gltf（npm install -g obj2gltf）
"""

import os
import sys
import re
import base64
import subprocess
import shutil
import logging
import argparse
import tempfile
from pathlib import Path
from datetime import datetime

try:
    from PIL import Image
except ImportError:
    print("错误：需要安装 Pillow。运行：pip install Pillow")
    sys.exit(1)

# ─── 默认配置 ────────────────────────────────────────────
DEFAULT_INPUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "simple")
DEFAULT_OUTPUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "output")
DEFAULT_TEMP_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "temp")
OSG_BIN_DIR = r"C:\Program Files (x86)\OpenSceneGraph\bin"
OSG_PLUGIN_DIR = os.path.join(OSG_BIN_DIR, "osgPlugins-3.7.0")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("osgb2glb")


def setup_osg_env():
    """配置 OSG 运行环境变量"""
    env = os.environ.copy()
    env["PATH"] = env.get("PATH", "") + os.pathsep + OSG_BIN_DIR
    env["OSG_LIBRARY_PATH"] = OSG_PLUGIN_DIR
    return env


def run_cmd(cmd, env=None, timeout=120):
    """
    执行外部命令并返回结果

    Args:
        cmd: 命令列表
        env: 环境变量字典
        timeout: 超时秒数

    Returns:
        (returncode, stdout, stderr)
    """
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            env=env,
            timeout=timeout,
            cwd=None,
        )
        return result.returncode, result.stdout, result.stderr
    except subprocess.TimeoutExpired:
        return -1, "", "命令超时"
    except FileNotFoundError:
        return -2, "", f"命令未找到: {cmd[0]}"


def osgb_to_obj(osgb_path, obj_path, env):
    """
    使用 osgconv 将 OSGB 转换为 OBJ 格式

    Args:
        osgb_path: 输入 OSGB 文件路径
        obj_path: 输出 OBJ 文件路径
        env: OSG 环境变量

    Returns:
        bool: 是否成功
    """
    osgconv = os.path.join(OSG_BIN_DIR, "osgconv.exe")
    code, out, err = run_cmd([osgconv, osgb_path, obj_path], env=env)
    if code != 0:
        log.warning(f"osgconv OSGB→OBJ 失败 (code={code}): {err.strip()}")
        return False
    return os.path.isfile(obj_path)


def osgb_to_osgt(osgb_path, osgt_path, env):
    """
    使用 osgconv 将 OSGB 转换为 OSGT 文本格式（用于提取嵌入纹理）

    Args:
        osgb_path: 输入 OSGB 文件路径
        osgt_path: 输出 OSGT 文件路径
        env: OSG 环境变量

    Returns:
        bool: 是否成功
    """
    osgconv = os.path.join(OSG_BIN_DIR, "osgconv.exe")
    code, out, err = run_cmd([osgconv, osgb_path, osgt_path], env=env, timeout=300)
    if code != 0:
        log.warning(f"osgconv OSGB→OSGT 失败 (code={code}): {err.strip()}")
        return False
    return os.path.isfile(osgt_path)


def extract_textures_from_osgt(osgt_path, work_dir):
    """
    从 OSGT 文本文件中提取嵌入的纹理数据并保存为 PNG

    Args:
        osgt_path: OSGT 文件路径
        work_dir: 纹理输出目录

    Returns:
        list[str]: 提取出的 PNG 文件名列表（不含目录）
    """
    png_files = []

    with open(osgt_path, "r", errors="replace") as f:
        content = f.read()

    # 如果没有纹理数据，直接返回
    if "Image TRUE" not in content:
        return png_files

    # 确保纹理子目录存在
    texture_dir_name = os.path.splitext(os.path.basename(osgt_path))[0]
    texture_dir = os.path.join(work_dir, texture_dir_name)
    os.makedirs(texture_dir, exist_ok=True)

    pos = 0
    while True:
        idx = content.find("Image TRUE", pos)
        if idx == -1:
            break

        # 在 Image TRUE 后 500 字符范围内查找元数据
        window = content[idx : idx + 500]
        fn_match = re.search(r'FileName\s+"([^"]+)"', window)
        size_match = re.search(r"Size\s+(\d+)\s+(\d+)\s+(\d+)", window)

        data_start = content.find("Data 1 {", idx)
        if data_start == -1:
            break
        data_end = content.find("}", data_start)
        if data_end == -1:
            break

        if fn_match and size_match:
            orig_filename = fn_match.group(1)
            w, h = int(size_match.group(1)), int(size_match.group(2))

            # 提取 base64 数据
            data_content = content[data_start + 8 : data_end]
            data_lines = (
                data_content.replace('"', "").replace("\n", "").replace(" ", "")
            )

            if not data_lines:
                pos = data_end + 1
                continue

            try:
                raw = base64.b64decode(data_lines)
                if len(raw) == w * h * 3:
                    img = Image.frombytes("RGB", (w, h), raw)
                    # 用原始文件名的 stem 命名 PNG
                    stem = os.path.splitext(os.path.basename(orig_filename))[0]
                    png_name = stem + ".png"
                    png_path = os.path.join(texture_dir, png_name)
                    img.save(png_path)
                    png_files.append(png_name)
                    log.info(f"  提取纹理: {png_name} ({w}x{h})")
                else:
                    log.warning(
                        f"  纹理数据大小不匹配: 期望 {w*h*3} 字节, 实际 {len(raw)} 字节"
                    )
            except Exception as e:
                log.warning(f"  纹理解码失败: {e}")

        pos = data_end + 1

    return png_files


def fix_mtl_references(mtl_path, texture_subdir):
    """
    修复 MTL 文件中的纹理路径引用，指向提取出的 PNG 文件

    Args:
        mtl_path: MTL 文件路径
        texture_subdir: 纹理子目录名（相对于 MTL 文件所在目录）
    """
    with open(mtl_path, "r", errors="replace") as f:
        content = f.read()

    # 将所有 map_Kd 行中的路径替换为 texture_subdir/*.png
    # 例如: map_Kd some/path/texture.jpg → map_Kd model_name/texture.png
    def replace_map_kd(match):
        orig_path = match.group(1)
        stem = os.path.splitext(os.path.basename(orig_path))[0]
        return f"map_Kd {texture_subdir}/{stem}.png"

    content = re.sub(r"map_Kd\s+(\S+)", replace_map_kd, content)

    with open(mtl_path, "w") as f:
        f.write(content)


def obj_to_glb(obj_path, glb_path):
    """
    使用 obj2gltf 将 OBJ 转换为 GLB

    Args:
        obj_path: 输入 OBJ 文件路径
        glb_path: 输出 GLB 文件路径

    Returns:
        bool: 是否成功
    """
    # Windows 上 npx/cmd 脚本在 subprocess 中可能找不到，直接用 node 调用 JS 入口
    obj2gltf_js = os.path.join(
        os.environ.get("APPDATA", ""),
        "npm", "node_modules", "obj2gltf", "bin", "obj2gltf.js",
    )
    if os.path.isfile(obj2gltf_js):
        cmd = ["node", obj2gltf_js, "-i", obj_path, "-o", glb_path]
    else:
        cmd = ["obj2gltf", "-i", obj_path, "-o", glb_path]
    code, out, err = run_cmd(cmd, timeout=120)
    if code != 0:
        log.warning(f"obj2gltf 失败 (code={code}): {err.strip()}")
        return False
    return os.path.isfile(glb_path)


def convert_single(osgb_path, output_dir, temp_dir, env):
    """
    转换单个 OSGB 文件为 GLB

    Args:
        osgb_path: 输入 OSGB 文件路径
        output_dir: GLB 输出目录
        temp_dir: 临时文件目录
        env: OSG 环境变量

    Returns:
        (bool, str): (是否成功, 错误信息或空字符串)
    """
    name = os.path.splitext(os.path.basename(osgb_path))[0]
    work_dir = os.path.join(temp_dir, name)
    os.makedirs(work_dir, exist_ok=True)

    obj_path = os.path.join(work_dir, name + ".obj")
    osgt_path = os.path.join(work_dir, name + ".osgt")
    glb_path = os.path.join(output_dir, name + ".glb")

    try:
        # 步骤1: OSGB → OBJ
        log.info(f"  [1/4] OSGB → OBJ")
        if not osgb_to_obj(osgb_path, obj_path, env):
            return False, "OSGB→OBJ 转换失败"

        # 步骤2: OSGB → OSGT（提取纹理）
        log.info(f"  [2/4] OSGB → OSGT（检查纹理）")
        has_textures = False
        if osgb_to_osgt(osgb_path, osgt_path, env):
            png_files = extract_textures_from_osgt(osgt_path, work_dir)
            if png_files:
                has_textures = True
                # 步骤3: 修复 MTL 中的纹理引用
                mtl_path = os.path.join(work_dir, name + ".mtl")
                if os.path.isfile(mtl_path):
                    log.info(f"  [3/4] 修复 MTL 纹理引用")
                    fix_mtl_references(mtl_path, name)
                else:
                    log.info(f"  [3/4] 未找到 MTL 文件，跳过纹理修复")

                # OSGT 不再需要，释放空间
                try:
                    os.remove(osgt_path)
                except OSError:
                    pass
            else:
                log.info(f"  [3/4] 未检测到嵌入纹理，跳过纹理提取")
        else:
            log.info(f"  [2/4] OSGT 转换失败，跳过纹理提取")

        # 步骤4: OBJ → GLB
        log.info(f"  [4/4] OBJ → GLB")
        if not obj_to_glb(obj_path, glb_path):
            return False, "OBJ→GLB 转换失败"

        size_kb = os.path.getsize(glb_path) / 1024
        tex_info = " (含纹理)" if has_textures else " (无纹理)"
        log.info(f"  完成: {name}.glb ({size_kb:.1f} KB){tex_info}")
        return True, ""

    except Exception as e:
        return False, str(e)


def cleanup_temp(temp_dir):
    """清理临时文件目录"""
    if os.path.isdir(temp_dir):
        try:
            shutil.rmtree(temp_dir)
            log.info(f"已清理临时目录: {temp_dir}")
        except Exception as e:
            log.warning(f"清理临时目录失败: {e}")


def main():
    """批量转换入口函数"""
    parser = argparse.ArgumentParser(description="OSGB 到 GLB 批量转换工具")
    parser.add_argument(
        "-i", "--input", default=DEFAULT_INPUT_DIR, help="输入 OSGB 目录"
    )
    parser.add_argument(
        "-o", "--output", default=DEFAULT_OUTPUT_DIR, help="输出 GLB 目录"
    )
    parser.add_argument(
        "--keep-temp", action="store_true", help="保留临时文件（用于调试）"
    )
    args = parser.parse_args()

    input_dir = os.path.abspath(args.input)
    output_dir = os.path.abspath(args.output)
    temp_dir = os.path.abspath(DEFAULT_TEMP_DIR)

    # 检查输入目录
    if not os.path.isdir(input_dir):
        log.error(f"输入目录不存在: {input_dir}")
        sys.exit(1)

    # 扫描 OSGB 文件
    osgb_files = sorted(
        [f for f in os.listdir(input_dir) if f.lower().endswith(".osgb")]
    )
    total = len(osgb_files)
    if total == 0:
        log.error(f"未找到 .osgb 文件: {input_dir}")
        sys.exit(1)

    log.info(f"=" * 60)
    log.info(f"OSGB → GLB 批量转换")
    log.info(f"输入目录: {input_dir}")
    log.info(f"输出目录: {output_dir}")
    log.info(f"找到 {total} 个 OSGB 文件")
    log.info(f"=" * 60)

    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(temp_dir, exist_ok=True)

    env = setup_osg_env()
    success_count = 0
    fail_count = 0
    failed_files = []

    start_time = datetime.now()

    for i, filename in enumerate(osgb_files, 1):
        osgb_path = os.path.join(input_dir, filename)
        name = os.path.splitext(filename)[0]
        log.info(f"[{i}/{total}] 处理: {filename}")

        ok, err = convert_single(osgb_path, output_dir, temp_dir, env)
        if ok:
            success_count += 1
        else:
            fail_count += 1
            failed_files.append((filename, err))
            log.error(f"  失败: {err}")

        # 每处理 20 个文件打印进度
        if i % 20 == 0:
            elapsed = (datetime.now() - start_time).total_seconds()
            rate = i / elapsed * 60 if elapsed > 0 else 0
            log.info(f"--- 进度: {i}/{total}, 成功 {success_count}, 失败 {fail_count}, 速率 {rate:.1f} 个/分钟 ---")

    elapsed = (datetime.now() - start_time).total_seconds()

    # 打印汇总
    log.info(f"=" * 60)
    log.info(f"转换完成")
    log.info(f"  总数:   {total}")
    log.info(f"  成功:   {success_count}")
    log.info(f"  失败:   {fail_count}")
    log.info(f"  耗时:   {elapsed:.1f} 秒")

    if failed_files:
        log.info(f"")
        log.info(f"失败列表:")
        for fn, err in failed_files:
            log.info(f"  {fn}: {err}")

    log.info(f"=" * 60)

    # 清理临时文件
    if not args.keep_temp:
        cleanup_temp(temp_dir)

    # 写入转换报告
    report_path = os.path.join(output_dir, "conversion_report.txt")
    with open(report_path, "w", encoding="utf-8") as f:
        f.write(f"OSGB → GLB 转换报告\n")
        f.write(f"生成时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
        f.write(f"{'=' * 60}\n")
        f.write(f"总数: {total}\n")
        f.write(f"成功: {success_count}\n")
        f.write(f"失败: {fail_count}\n")
        f.write(f"耗时: {elapsed:.1f} 秒\n")
        if failed_files:
            f.write(f"\n失败文件:\n")
            for fn, err in failed_files:
                f.write(f"  {fn}: {err}\n")
    log.info(f"报告已保存: {report_path}")


if __name__ == "__main__":
    main()
