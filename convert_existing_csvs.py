import csv
import sys
from pathlib import Path

def convert_csv(file_path):
    path = Path(file_path)
    if not path.exists():
        print(f"File {file_path} does not exist.")
        return True

    # Read existing content with comma delimiter
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as f:
            reader = csv.reader(f, delimiter=",")
            rows = list(reader)
    except PermissionError:
        print(f"Error: Permission denied when reading {file_path}. Please close the file if it is open in Excel.")
        return False
    except Exception as e:
        print(f"Error reading {file_path}: {e}")
        return False

    if not rows:
        print(f"File {file_path} is empty.")
        return True

    # Write back with semicolon delimiter
    try:
        with path.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f, delimiter=";")
            writer.writerows(rows)
        print(f"Successfully converted {file_path} to semicolon-separated (Indonesian Excel per-column format).")
        return True
    except PermissionError:
        print(f"\n[IMPORTANT] ERROR: Permission denied when writing to {file_path}.")
        print("Ini biasanya terjadi karena berkas tersebut sedang dibuka di Microsoft Excel.")
        print("Silakan TUTUP Microsoft Excel untuk berkas tersebut dan jalankan perintah ini kembali.\n")
        return False
    except Exception as e:
        print(f"Error writing to {file_path}: {e}")
        return False

def main():
    success_comments = convert_csv("data/raw/threads_comments.csv")
    success_posts = convert_csv("data/raw/threads_posts.csv")
    if not (success_comments and success_posts):
        sys.exit(1)

if __name__ == "__main__":
    main()
