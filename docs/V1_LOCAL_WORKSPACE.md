# Sử dụng Customs AI Checker V1 trên máy local

Chạy ứng dụng theo [README](../README.md) và mở [trang làm việc](http://127.0.0.1:8000/).
Ứng dụng lưu tệp nguồn và lịch sử hồ sơ trên máy. Chỉ phục vụ qua địa chỉ loopback.

1. Chọn **Hàng không** hoặc **Đường biển** và tạo hồ sơ. Tải Commercial Invoice,
   Packing List, AWB hoặc B/L và Arrival Notice (AN). Bấm **Trích xuất chứng từ**.
2. Mở từng chứng từ để xem giá trị, dữ liệu gốc, trang PDF hoặc ô Excel và các vấn
   đề trích xuất. Xác nhận phạm vi lô, cấp chứng từ và bản đang có hiệu lực. Nếu
   dùng bản mới thay bản cũ, chọn **Loại bản này khỏi hồ sơ** và ghi căn cứ.
   Có thể đưa bản cũ vào lại để review. Sau khi trích xuất lại, xác nhận lại các
   bản trích xuất vừa thay đổi.
3. Nhập các giá trị tờ khai và dòng hàng. Với một hóa đơn, nhập số dòng gốc của hóa
   đơn. Với nhiều hóa đơn, nhập `SỐ_HÓA_ĐƠN:SỐ_DÒNG`. Cung cấp ngày cho từng hóa
   đơn bằng cặp `SỐ=YYYY-MM-DD`. Packing List cần tổng kiện, loại kiện và
   trọng lượng cả bì. Dùng nhãn đơn vị riêng trên cùng trang hoặc sheet với trọng
   lượng của Packing List và vận đơn. Khi khai mã hàng hoặc model, ứng dụng
   đối chiếu chính xác với dòng Invoice tương ứng và giữ nguyên số 0 đầu.
   Nếu có seal, nhập các số đã khai để kiểm tra với vận đơn và AN.
4. Cung cấp danh mục loại hình và cơ quan hải quan đã xác minh, kèm phiên bản và
   căn cứ. Với SEA, cần thêm danh mục đúng chỉ tiêu địa điểm xếp hàng. Các ca kiểm
   thử chỉ dùng mã giả lập. Hồ sơ thật cần danh mục do đơn vị sử dụng cung cấp.
   Khi C/O, giấy phép hoặc chứng nhận kiểm tra chuyên ngành có áp dụng, tải tệp
   tương ứng, xác nhận phạm vi và nhập số tham chiếu đã khai. Phần đối chiếu kiểm
   tra sự hiện diện và trùng khớp của số tham chiếu. Xác nhận hiệu lực và căn cứ áp
   dụng thuộc người có chuyên môn.
5. Bấm **Lưu bản nháp**, rồi **Chạy kiểm tra**. Báo cáo tách riêng tuân thủ tờ khai,
   đối soát chứng từ và trạng thái sẵn sàng. `NOT_CHECKED` ở trường trọng yếu dẫn
   đến `BLOCK`. Xem dữ liệu nguồn, lý do và hành động tiếp theo, rồi lưu phiên bản
   sửa và kiểm tra lại. Bấm tên tệp trong báo cáo để xem bằng chứng nguồn.
   Có thể tải báo cáo JSON hoặc Excel và xem lịch sử. Excel có các sheet Tổng
   quan, Kiểm tra và Bằng chứng. Báo cáo cũ hiển thị trạng thái hiện tại là `BLOCK`.

Quản trị viên có thể cấu hình `CHECKER_OPERATOR_TOKENS` để yêu cầu mã người
thao tác khi lưu bản nháp và gửi đề nghị ngoại lệ. Dùng đối tượng JSON ánh xạ
tên người với mã riêng dài tối thiểu 32 ký tự. Ứng dụng ghi tên từ cấu hình
sau khi kiểm tra mã. Nhập mã tại mục **Xác thực người thao tác**. Phiên bản này
được thiết kế cho truy cập trên máy local với tài khoản hệ điều hành được tin cậy.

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
vận đơn hoặc AN cấp master/house, cộng gộp Packing List tách lô, xác quyết quan hệ
container–seal, thuế suất và các kịch bản cần danh mục chuyên ngành. Kiểm tra
trọng lượng tịnh so sánh số liệu có cùng phạm vi và đơn vị giữa AN và Packing List
khi cả hai cung cấp. Hệ thống cũng kiểm tra trọng lượng tịnh không vượt cả bì
trên cùng chứng từ và kiểm tra hình thức mã HS
được khai. Quyết định phân loại HS và nội dung pháp lý do người có chuyên môn phụ
trách. Kiểm chứng với chứng từ thực đã khử định danh còn chờ dữ liệu được phép
sử dụng và đánh giá độc lập.
