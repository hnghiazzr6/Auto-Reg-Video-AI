# Video AI Studio

**made by hnghiazzr6**

Ứng dụng Python có giao diện tiếng Việt, cho phép tạo video AI, cắt video thành đoạn, lồng tiếng và chỉnh âm thanh. Có thể đổi giao diện sáng/tối.

## Chạy trên Windows

1. Cài Python 3.10 trở lên và FFmpeg. Thêm `ffmpeg.exe` vào `PATH` để dùng tính năng cắt và lồng tiếng.
2. Mở thư mục bằng PowerShell hoặc Terminal.
3. Chạy `python app.py` hoặc mở `launch.bat`.

## Dùng API Gemini

Trong tab **Cấu hình API**, thêm hồ sơ Gemini, nhập API key rồi chọn **Kiểm tra API**. Cấu hình chỉ lưu vào `config.json` sau khi máy chủ trả HTTP 200. Tab **Tạo video AI** cho phép chọn hồ sơ API đã lưu và nhập prompt.

Nếu máy chủ trả lỗi `HTTP 429` với thông báo `limit: 0 requests per day on Free Tier`, khóa Gemini đó hiện không có lượt tạo video miễn phí. Nâng cấp hạn mức theo trang giới hạn Gemini hoặc chọn API key/dịch vụ khác có quota. Đây là giới hạn của gói API, không phải lỗi giao diện tool.

## Cắt một đoạn và lồng tiếng

Ở tab **Cắt & lồng tiếng**, chọn video nguồn và thời lượng mỗi đoạn, sau đó nhấn **Cắt thành đoạn**. Chọn đoạn cần sửa trong danh sách clip rồi nhấn **Chọn đoạn này**. Chọn file giọng đọc, chỉnh âm lượng hoặc tông giọng, sau đó nhấn **Xuất video đã lồng tiếng**. Tool xuất riêng clip đang chọn.

## Dữ liệu

- `config.json`: hồ sơ API và cấu hình. API key được lưu dạng văn bản trên máy tính.
- `video_studio.db`: lịch sử tác vụ SQLite.
- `output/`: thư mục video xuất ra.
