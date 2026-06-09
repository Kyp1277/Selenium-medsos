import csv
import re
from pathlib import Path
import sys

def clean_text(text):
    if not text:
        return ""
    # Remove carriage returns and replace newlines with a space
    text = text.replace("\r\n", " ").replace("\n", " ").replace("\r", " ")
    # Replace multiple spaces with a single space
    text = re.sub(r"\s+", " ", text)
    return text.strip()

def reconstruct_and_clean(file_path):
    path = Path(file_path)
    if not path.exists():
        print(f"File {file_path} not found.")
        return False

    print(f"\nReconstructing and cleaning {file_path}...")

    # Read raw lines
    with path.open("r", encoding="utf-8-sig") as f:
        raw_lines = f.readlines()

    if not raw_lines:
        print(f"File {file_path} is empty.")
        return True

    reconstructed_rows = []
    current_row_lines = []

    # Determine the first key from header
    first_line_raw = raw_lines[0].strip().replace('"', '').replace("'", "")
    if ";" in first_line_raw:
        header_cols = [c.strip() for c in first_line_raw.split(";")]
    else:
        header_cols = [c.strip() for c in first_line_raw.split(",")]

    if not header_cols:
        print(f"Could not parse header for {file_path}.")
        return False

    start_key = header_cols[0] # e.g. "platform"

    # Indicators for a new row start
    row_start_patterns = [
        f"{start_key},", f"{start_key};",
        f'"{start_key},', f'"{start_key};'
    ]
    platforms = ["threads", "tiktok", "youtube", "instagram", "twitter", "facebook"]
    for p in platforms:
        row_start_patterns.extend([
            f"{p},", f"{p};",
            f'"{p},', f'"{p};'
        ])

    for line in raw_lines:
        line_str = line.strip()
        is_new_row = False
        for pattern in row_start_patterns:
            if line_str.startswith(pattern):
                is_new_row = True
                break

        # If it's a new row and we have accumulated lines, process the previous row
        if is_new_row and current_row_lines:
            reconstructed_rows.append("".join(current_row_lines))
            current_row_lines = [line]
        else:
            current_row_lines.append(line)

    # Add the last row
    if current_row_lines:
        reconstructed_rows.append("".join(current_row_lines))

    print(f"Grouped into {len(reconstructed_rows)} raw records.")

    # Now parse each record
    parsed_records = []
    header = None
    num_cols = 0

    for idx, record in enumerate(reconstructed_rows):
        rec_clean = record.strip().replace("\r\n", " ").replace("\n", " ").replace("\r", " ")
        if rec_clean.startswith('"') and rec_clean.endswith('"'):
            # Strip outer quotes and unescape inner double quotes
            rec_clean = rec_clean[1:-1].replace('""', '"')

        # Check if it uses semicolon or comma
        if ";" in rec_clean and (rec_clean.count(";") > rec_clean.count(",")):
            delim = ";"
        else:
            delim = ","

        # Parse using csv reader
        try:
            reader = csv.reader([rec_clean], delimiter=delim)
            row = next(reader)
        except Exception as e:
            print(f"Error parsing record {idx}: {e}")
            continue

        # For header
        if idx == 0:
            header = [h.strip() for h in row]
            print(f"Header found: {header}")
            num_cols = len(header)
            continue

        # Make sure row has enough columns
        if len(row) < num_cols:
            row += [""] * (num_cols - len(row))
        elif len(row) > num_cols:
            row = row[:num_cols]

        # Map columns to dict for cleaning
        record_dict = dict(zip(header, row))

        # Clean multiline texts
        for text_col in ["comment_text", "post_text"]:
            if text_col in record_dict:
                record_dict[text_col] = clean_text(record_dict[text_col])

        # Clean other fields to make sure no accidental newlines or delimiters
        for k, v in record_dict.items():
            if k not in ["comment_text", "post_text"]:
                record_dict[k] = str(v).strip().replace("\n", " ").replace("\r", " ").replace(";", " ")

        parsed_records.append(record_dict)

    # Write back clean rows using semicolon delimiter
    try:
        with path.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=header, delimiter=";")
            writer.writeheader()
            for rec in parsed_records:
                writer.writerow(rec)
        print(f"Successfully cleaned and saved {len(parsed_records)} rows to {file_path}.")
        return True
    except PermissionError:
        print(f"\n[IMPORTANT] ERROR: Permission denied when writing to {file_path}.")
        print(f"Berkas '{file_path}' sedang terbuka di Microsoft Excel.")
        print("Silakan TUTUP Excel terlebih dahulu untuk berkas tersebut dan jalankan kembali.\n")
        return False

def main():
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except:
        pass

    files_to_clean = [
        "data/raw/threads_comments.csv",
        "data/raw/threads_posts.csv",
        "data/raw/tiktok_comments.csv",
        "data/raw/instagram_comments.csv",
        "data/raw/twitter_comments.csv",
        "data/raw/facebook_comments.csv",
        "data/raw/youtube_comments.csv",
        "data/raw/youtube_videos.csv",
    ]

    all_success = True
    for file_path in files_to_clean:
        # Check if file exists before attempting to clean
        if Path(file_path).exists():
            success = reconstruct_and_clean(file_path)
            if not success:
                all_success = False
        else:
            print(f"Skipping non-existent file: {file_path}")

    if not all_success:
        sys.exit(1)

if __name__ == "__main__":
    main()
