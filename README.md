# Cyberduck MCP

MCP server cho phép Claude (hoặc Codex, Cursor…) làm việc với mọi server bạn đã lưu trong Cyberduck: SFTP, FTP/FTPS, WebDAV, S3, B2, Google Drive, Dropbox, OneDrive…

Server gọi **duck** (bản dòng lệnh của Cyberduck) và đọc **bookmark** của Cyberduck, nên bạn chỉ cần nói "liệt kê thư mục renders trên VPS Render" là xong. Mật khẩu không đi qua MCP: duck tự lấy từ Windows Credential Manager, cùng chỗ Cyberduck lưu.

## Tools

| Tool | Làm gì |
|---|---|
| `list_bookmarks` | Liệt kê các server đã lưu trong Cyberduck |
| `list_dir` | Xem nội dung thư mục trên server |
| `download` | Tải file/thư mục về máy |
| `upload` | Đẩy file/thư mục lên server |
| `sync` | Đồng bộ thư mục (upload / download / mirror) |
| `read_text_file` | Đọc nhanh file text (log, config, .srt, .json…) |
| `make_dir` | Tạo thư mục |
| `move` | Đổi tên / di chuyển |
| `copy` | Copy, kể cả giữa 2 server khác nhau |
| `delete` | Xoá vĩnh viễn — phải gọi 2 lần, lần 2 với `confirm=true` |
| `duck_info` | Kiểm tra duck, thư mục bookmark, chế độ chỉ đọc |

`target` có thể là tên bookmark (không phân biệt hoa thường, gõ một phần cũng được) hoặc URL đầy đủ như `sftp://user@host/path/`.

## Cài trên Windows

1. **Cài duck (Cyberduck CLI)** — khác với app Cyberduck:
   - `choco install duck`, hoặc tải bộ cài MSI ở https://duck.sh
   - Kiểm tra: mở PowerShell mới, gõ `duck --version`
2. **Cài uv** (để chạy Python, tự cài thư viện):
   `winget install astral-sh.uv`
3. **Đặt thư mục `cyberduck-mcp`** ở đâu đó, ví dụ `C:\Users\<tên bạn>\cyberduck-mcp\`
4. **Lưu mật khẩu:** với mỗi server, mở Cyberduck, kết nối một lần và tick *Save password*. Server dùng OAuth (Google Drive, Dropbox, OneDrive) thì chạy một lần trong PowerShell, ví dụ `duck --list googledrive:/` để đăng nhập.

### Claude Desktop

Settings → Developer → Edit Config, thêm vào `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "cyberduck": {
      "command": "uv",
      "args": ["run", "C:\\Users\\<tên bạn>\\cyberduck-mcp\\server.py"]
    }
  }
}
```

Khởi động lại Claude Desktop.

### Codex

Thêm vào `%USERPROFILE%\.codex\config.toml`:

```toml
[mcp_servers.cyberduck]
command = "uv"
args = ["run", "C:\\Users\\<tên bạn>\\cyberduck-mcp\\server.py"]
```

## Tuỳ chọn (biến môi trường)

Thêm vào mục `"env": { ... }` trong config:

| Biến | Ý nghĩa |
|---|---|
| `DUCK_PATH` | Đường dẫn tới `duck.exe` nếu không có trong PATH |
| `CYBERDUCK_MCP_READONLY` | `1` = chỉ cho xem/tải về, chặn upload/xoá/di chuyển |
| `CYBERDUCK_BOOKMARKS_DIR` | Thư mục bookmark khác (mặc định `%APPDATA%\Cyberduck\Bookmarks`, có cả bản Microsoft Store) |
| `CYBERDUCK_MCP_TIMEOUT` | Giới hạn thời gian cho mỗi lượt truyền file, giây (mặc định 3600) |

Ví dụ bật chế độ chỉ đọc cho server của khách:

```json
"cyberduck": {
  "command": "uv",
  "args": ["run", "C:\\Users\\<tên bạn>\\cyberduck-mcp\\server.py"],
  "env": { "CYBERDUCK_MCP_READONLY": "1" }
}
```

## Lỗi hay gặp

- **"Không tìm thấy duck"** → chưa cài duck CLI, hoặc chưa mở lại Claude sau khi cài. Đặt `DUCK_PATH`.
- **Lỗi đăng nhập** → chưa lưu mật khẩu (bước 4). MCP không bao giờ hỏi mật khẩu để tránh bị treo.
- **Bookmark không hiện** → gọi `duck_info` để xem đang đọc thư mục nào, rồi đặt `CYBERDUCK_BOOKMARKS_DIR`.

## Câu lệnh thử

- "Liệt kê các server trong Cyberduck"
- "Upload thư mục D:\Export\Trailer_v3 lên VPS Render, vào /var/www/renders"
- "Đọc file log cuối cùng trong /logs trên server staging"
- "Đồng bộ thư mục deliverables của khách về D:\Clients\ABC"
