"""核对详细设计版本、子文档摘要和拟改动的文件。仅读取文件。"""

import argparse
import hashlib
import ntpath
import re
import stat
import sys
from pathlib import Path, PureWindowsPath


SHA256_PATTERN = r"[0-9a-fA-F]{64}"
FILE_LIST_NAMES = ("app-files", "app-design-files")


def read_file_lists(document):
    """只识别独立代码块，忽略其他围栏代码块里展示的示例。"""
    fence = None
    section = None
    lists = {}
    for line in document.splitlines():
        match = re.fullmatch(r" {0,3}(`{3,}|~{3,})(.*)", line)
        if fence is None:
            if match:
                fence, info = match.groups()
                label = info.strip()
                if label in FILE_LIST_NAMES:
                    if label in lists:
                        raise ValueError(f"设计中有多个 {label} 代码块。")
                    section = label
                    lists[label] = []
        elif (match and match[1][0] == fence[0] and len(match[1]) >= len(fence)
              and not match[2].strip()):
            fence = None
            section = None
        elif section is not None:
            lists[section].append(line)

    if section is not None:
        raise ValueError(f"{section} 代码块缺少结束围栏。")
    if not lists.get("app-files"):
        raise ValueError("设计中需要一个非空的 app-files 代码块。")
    if "app-design-files" in lists and not lists["app-design-files"]:
        raise ValueError("app-design-files 代码块需要列出至少一个子文档。")
    return lists


def project_file(root, name):
    """验证项目相对路径，保留尚待创建的文件。"""
    parts = name.split("/")
    if not name or name != name.strip() or re.search(r'[\\<>:"|?*\x00-\x1f\x7f]', name):
        raise ValueError(f"需要用 / 分隔的确切相对文件路径：{name!r}")
    for part in parts:
        if part in ("", ".", "..") or part.endswith((" ", ".")):
            raise ValueError(f"路径分段无效：{name!r}")
        reserved = ntpath.isreserved(part) if hasattr(ntpath, "isreserved") else PureWindowsPath(part).is_reserved()
        if reserved:
            raise ValueError(f"路径包含系统保留名称：{name!r}")

    target = root.joinpath(*parts)
    if target.resolve() != target:
        raise ValueError(f"请使用文件的实际项目路径，避免通过别名访问：{name!r}")
    current = root
    for index, part in enumerate(parts):
        current /= part
        try:
            info = current.lstat()
        except FileNotFoundError:
            break
        if stat.S_ISLNK(info.st_mode):
            raise ValueError(f"路径经过符号链接：{name!r}")
        if index < len(parts) - 1:
            if not stat.S_ISDIR(info.st_mode):
                raise ValueError(f"路径的上级不是目录：{name!r}")
        elif not stat.S_ISREG(info.st_mode) or info.st_nlink > 1:
            raise ValueError(f"需要普通文件或待创建的文件，路径不能是目录或硬链接：{name!r}")
    return target


def check_design_files(root, lines, design, allowed):
    """核对独立送审的文件，要求每个文件存在且与记录的字节摘要一致。"""
    seen = set()
    for line in lines:
        entry = re.fullmatch(rf"({SHA256_PATTERN})  (.+)", line)
        if entry is None:
            raise ValueError(f"子文档条目需要完整 SHA-256、两个空格和相对路径：{line!r}")
        expected, name = entry.groups()
        target = project_file(root, name)
        if target == design:
            raise ValueError("主设计文档不能列入自己的子文档清单。")
        if target in seen:
            raise ValueError(f"子文档清单中有重复路径：{name!r}")
        if target in allowed:
            raise ValueError(f"送审子文档不能同时列入实施文件清单：{name!r}")
        seen.add(target)
        try:
            actual = hashlib.sha256(target.read_bytes()).hexdigest()
        except FileNotFoundError:
            raise ValueError(f"送审子文档缺失：{name!r}") from None
        if actual != expected.lower():
            raise ValueError(f"送审子文档的 SHA-256 不一致：{name!r}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path, help="项目根目录")
    parser.add_argument("--design", required=True, help="设计文档的项目相对路径，使用 /")
    parser.add_argument("--file", action="append", default=[], help="待核对的相对路径，使用 /，可重复")
    parser.add_argument(
        "--design-sha256", "--approved-sha256",
        help="阶段记录中的设计文件 SHA-256，核对候选路径时必填",
    )
    args = parser.parse_args()
    try:
        if args.file and args.design_sha256 is None:
            raise ValueError("核对候选路径需要传入阶段记录中的 --design-sha256。")
        if args.design_sha256 is not None and not re.fullmatch(SHA256_PATTERN, args.design_sha256):
            raise ValueError("--design-sha256 需要 64 位十六进制摘要。")
        root = args.root.resolve(strict=True)
        if not root.is_dir():
            raise ValueError("项目根路径必须是目录。")
        design = project_file(root, args.design)
        content = design.read_bytes()
        digest = hashlib.sha256(content).hexdigest()
        if args.design_sha256 is not None and digest != args.design_sha256.lower():
            raise ValueError("当前设计与阶段记录中的 SHA-256 不一致。")
        lists = read_file_lists(content.decode("utf-8-sig"))
        names = lists["app-files"]
        allowed = set()
        for name in names:
            target = project_file(root, name)
            if target == design:
                raise ValueError("设计文档本身不能列入实施文件清单。")
            if target in allowed:
                raise ValueError(f"清单中有重复路径：{name!r}")
            allowed.add(target)
        design_files = lists.get("app-design-files", [])
        check_design_files(root, design_files, design, allowed)
        for name in args.file:
            project_file(root, name)
            if name not in names:
                raise ValueError(f"文件未列入设计清单：{name!r}")
    except (OSError, ValueError, RuntimeError) as error:
        print(f"未通过：{error}", file=sys.stderr)
        return 1
    print(f"路径检查通过。清单共 {len(allowed)} 个文件，已核对 {len(args.file)} 个候选路径。")
    if design_files:
        print(f"已核对子文档：{len(design_files)} 个。")
    print(f"SHA-256 = {digest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
