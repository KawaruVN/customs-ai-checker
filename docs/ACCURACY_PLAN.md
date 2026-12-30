# Kế hoạch nâng độ chính xác của Customs AI Checker

## Đo kết quả trên dữ liệu có đáp án

- Ghi loại chứng từ, giá trị in, giá trị chuẩn hóa, đơn vị và trang PDF hoặc ô
  Excel mà người kiểm tra xác nhận. Dùng mẫu giả lập trong Git và chỉ kiểm tra
  chứng từ thật trên máy với quyền sử dụng phù hợp.
- Báo riêng số trường đúng, số trường sai được chấp nhận và số trường hệ thống
  đưa vào diện xem lại. Tính tỷ lệ đúng trên các trường được chấp nhận và tỷ lệ
  bao phủ trên các trường đủ bằng chứng. Lỗi nguồn hoặc vai trò tính là sai dù
  giá trị tình cờ trùng.
- Dùng cùng bộ dữ liệu để so trước và sau. Giữ một nhóm mẫu dành cho kiểm tra
  độc lập, có bản scan mờ, tiêu đề song ngữ, tài liệu nhiều trang, số 0 đầu,
  trang hướng dẫn, chứng từ bị nhận nhầm và dữ liệu mâu thuẫn. Báo số mẫu theo
  loại và chất lượng, vì một lô kiểm thử chưa thể đại diện cho sản phẩm.

## Thứ tự triển khai

| Ưu tiên | Thay đổi | Điều kiện nghiệm thu |
|---|---|---|
| 1 | Tăng độ chính xác của C/O Form E. Đọc lại số trong vùng có nhãn rõ, thu hẹp cách xác định ngày cấp và giữ riêng kết quả chưa xác minh. | Ca có số 0 đầu giữ đúng từng ký tự. Bất đồng, dữ liệu cắt mất hoặc nhiều số cạnh tranh vẫn yêu cầu xem lại. Trang hướng dẫn không tạo bằng chứng. |
| 2 | Mở rộng bộ nghiệm thu Invoice, Packing List, B/L, AWB và AN trên nhiều bố cục. Kiểm tra cả vai trò, số lượng dòng, phép tính, nguồn và việc dừng khi thiếu dữ liệu. | So sánh được trước và sau theo từng nhóm. Các ca nhận nhầm chứng từ và gán sai vai trò vẫn bị chặn. |
| 3 | Nhập hai mẫu Excel tờ khai đã xác định và giữ nguồn đến từng ô. Đối chiếu độc lập với Invoice, giữ dấu vết khi hai tệp tờ khai mâu thuẫn. | Kiểm tra dòng thiếu, trùng, số 0 đầu, công thức và sheet ẩn. Các giá trị đề xuất cần người dùng xác nhận trước khi lưu bản tờ khai dùng để kiểm tra. |
| 4 | Bổ sung bộ kiểm tra hồ sơ đường bộ sau khi chốt nguồn bắt buộc và điều kiện xử lý thiếu hoặc mâu thuẫn. | Hồ sơ ROAD có báo cáo lý do, nguồn và trạng thái rõ. Chạy lại SEA/AIR để bảo vệ hành vi đã kiểm chứng. |

Quyết định đối soát luôn dựa trên chính sách nguồn đã duyệt. Tỷ lệ nhận diện
cải thiện chỉ được báo khi có kết quả kiểm thử và đối chiếu với đáp án.

## Kết quả vòng 1

- Trên một C/O thật có ba trang chứng nhận và một trang hướng dẫn, số C/O
  khớp chữ in ở 3/6 lượt đọc toàn trang và 6/6 lượt đọc vùng số. Đáp án được
  kiểm tra trực tiếp trên cả ba trang. Kết quả đo áp dụng cho tài liệu này.
- Khi hai lượt đọc toàn trang lệch số, ứng dụng chỉ đọc lại nếu xác định được
  duy nhất vùng số nằm sau nhãn trên cùng dòng. Cả hai bộ OCR đọc lại cùng vùng
  ở độ phân giải cao hơn. Chỉ dùng kết quả trùng nhau và khớp với một trong các
  giá trị ban đầu. Giá trị đầu và kết quả đọc lại đều lưu kèm trang nguồn.
- Ngày cấp của C/O thử vẫn cần xem lại. Bộ ca giả lập kiểm tra chữ số 0 đầu,
  số cạnh tranh, vùng cắt sai, nhãn gần giống, độ tin cậy thấp và ngày in liền
  không có khoảng trắng.
- Chạy lại cả sáu tệp của lô. Invoice giữ 45 dòng và tổng dòng khớp tổng in.
  Chứng từ đường bộ vẫn được chặn khỏi hồ sơ biển. Tệp gốc giữ nguyên.
- 105 ca tập trung và 1.882 ca hồi quy đạt. Mỗi lượt có hai cảnh báo thư viện.
  Kiểm tra khoảng trắng trong thay đổi đạt.

## Kiểm tra lại trên máy Windows

- Đọc lại vùng ngày ở ô 12 của C/O Form E bằng hai bộ OCR cục bộ cho kết quả
  trùng nhau trên ba trang chứng nhận. Trang hướng dẫn được tách riêng.
- Hai tệp Excel có 45 dòng tương ứng, một cảnh báo về dấu phân cách trị giá.
  So sánh độc lập theo tập cặp số lượng và thành tiền, có tính số lần xuất hiện,
  cho 45 cặp khớp với Invoice và tổng tiền khớp. Phép thử này chưa xác nhận
  danh tính hoặc mã HS từng mặt hàng. Sáu tệp gốc giữ nguyên sau kiểm thử.
- Kiểm thử trên Edge với dữ liệu giả lập đã đi từ `BLOCK` qua sửa trọng lượng
  tới `READY` và tải được báo cáo Excel, JSON. Thay đổi chưa lưu chặn đọc và
  xuất kết quả cũ. Hồ sơ chỉ có hai tệp Excel vẫn bị chặn.
- Phạm vi nghiệm thu kỹ thuật là SEA và AIR. Chưa có chính sách nguồn áp dụng
  cho ROAD. Các kết quả trên không thay cho kiểm tra độc lập hoặc duyệt triển khai.
