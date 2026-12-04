# Sử dụng Customs AI Checker V1 trên máy local

Chạy ứng dụng theo [README](../README.md) và mở [trang làm việc](http://127.0.0.1:8000/).
Ứng dụng lưu tệp nguồn và lịch sử hồ sơ trên máy. Chỉ phục vụ qua địa chỉ loopback.

1. Chọn **Hàng không** hoặc **Đường biển** và tạo hồ sơ. Tải Commercial Invoice,
   Packing List, AWB hoặc B/L và Arrival Notice (AN). Bấm **Trích xuất chứng từ**.
2. Mở từng chứng từ để xem giá trị, dữ liệu gốc, trang PDF hoặc ô Excel và các vấn
   đề trích xuất. Xác nhận phạm vi lô, cấp chứng từ và bản đang có hiệu lực. Nếu
   dùng bản mới thay bản cũ, ghi rõ lý do loại trừ bản cũ. Sau khi trích xuất lại,
   xác nhận lại các bản trích xuất vừa thay đổi.
3. Nhập các giá trị tờ khai và dòng hàng. Với một hóa đơn, nhập số dòng gốc của hóa
   đơn. Với nhiều hóa đơn, nhập `SỐ_HÓA_ĐƠN:SỐ_DÒNG`. Cung cấp ngày cho từng hóa
   đơn bằng cặp `SỐ=YYYY-MM-DD`. Packing List cần tổng kiện, loại kiện và
   trọng lượng cả bì. Dùng nhãn đơn vị riêng trên cùng trang hoặc sheet với trọng
   lượng của Packing List và vận đơn. Ghi căn cứ về vai trò, chi phí và chứng từ điều kiện.
4. Cung cấp danh mục loại hình và cơ quan hải quan đã xác minh, kèm phiên bản và
   căn cứ. Với SEA, cần thêm danh mục đúng chỉ tiêu địa điểm xếp hàng. Các ca kiểm
   thử chỉ dùng mã giả lập. Hồ sơ thật cần danh mục do đơn vị sử dụng cung cấp.
5. Bấm **Lưu bản nháp**, rồi **Chạy kiểm tra**. Báo cáo tách riêng tuân thủ tờ khai,
   đối soát chứng từ và trạng thái sẵn sàng. `NOT_CHECKED` ở trường trọng yếu dẫn
   đến `BLOCK`. Xem dữ liệu nguồn, lý do và hành động tiếp theo, rồi lưu phiên bản
   sửa và kiểm tra lại. Có thể tải báo cáo JSON và xem lịch sử.

Một số khác biệt giữa chứng từ có thể gửi đề nghị xác nhận từ báo cáo hiện hành.
Quản trị viên cấu hình biến môi trường `CHECKER_REVIEWER_TOKENS` cho tiến trình
server bằng một đối tượng JSON ánh xạ tên từng người có thẩm quyền với mã riêng
dài ít nhất 32 ký tự. Mỗi mã nên được tạo ngẫu nhiên, lưu riêng và cấp cho đúng
người. Mã được nhập ở bước xác nhận. Khác biệt đã xác nhận vẫn xuất hiện trong
báo cáo. Mọi điều kiện bắt buộc về danh tính lô và giá trị theo nguồn vẫn được kiểm tra.

Đề nghị sửa dữ liệu trích xuất cần mã người duyệt khi lưu. Báo cáo hiển thị dữ liệu
gốc và đề nghị ở riêng hai phần. Hồ sơ tiếp tục `BLOCK` cho tới khi đối chiếu
lại nguồn, bỏ đề nghị hoặc đưa vào bản trích xuất mới từ chứng từ đã xác minh.
Bạn vẫn có thể sửa và lưu giá trị của **tờ khai** để kiểm tra lại như bình thường.

Phạm vi kiểm tra dùng [chính sách nguồn nội bộ](decisions/ADR-004-arrival-declaration-source-policy.md).
Giới hạn hiện tại gồm bảng dòng hàng từ PDF, trích xuất tờ khai PDF/OCR, gộp nhiều
vận đơn hoặc AN cấp master/house, cộng gộp Packing List tách lô, đối chiếu seal,
thuế suất, đối chiếu trọng lượng tịnh giữa các nguồn, model hàng và các kịch bản
cần danh mục chuyên ngành. Hệ thống kiểm tra trọng lượng tịnh không vượt cả bì
trên cùng chứng từ và kiểm tra hình thức mã HS
được khai. Quyết định phân loại HS và nội dung pháp lý do người có chuyên môn phụ
trách. Kiểm chứng với chứng từ thực đã khử định danh còn chờ dữ liệu được phép
sử dụng và đánh giá độc lập.
