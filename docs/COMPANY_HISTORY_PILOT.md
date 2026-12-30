# Đề xuất thử nghiệm đối chiếu lịch sử công ty

Trạng thái đề xuất. Chưa thu thập kho dữ liệu, huấn luyện mô hình hay bật tra cứu lịch sử trong Kiểm nhanh.

Mục tiêu là giúp người khai nhìn ra thay đổi bất thường giữa lô hiện tại và các lô đã xác minh của cùng khách hàng. Tuân theo [Constitution §17](../PROJECT_CONSTITUTION.md) và [Master Spec §28–29](../MASTER_SPEC.md). Tệp kéo vào Kiểm nhanh không tự động trở thành dữ liệu lịch sử.

## Phạm vi thử

1. Chọn một khách hàng, một nhóm mặt hàng lặp lại và các thư mục đã được phép dùng. Chỉ lập danh sách tệp cục bộ trong phạm vi này. Tách chứng từ nháp, bị thay thế, bị hủy, thiếu căn cứ và tệp trùng nội dung. Không lấy bản mới nhất theo giờ sửa tệp làm bản chuẩn.
2. Tạo tập tham khảo từ lô đã chốt. Giữ mã khách hàng, mã hàng gốc, model, mô tả, đơn vị, xuất xứ, HS từng khai, ngày và bản khai. Mỗi giá trị có nguồn tệp, trang hoặc ô, phiên bản, người xác minh và thời điểm. Không thu thập thông tin liên hệ, chữ ký hay tài khoản ngân hàng cho mục tiêu này.
3. Tách riêng 20 lô theo thời gian để đánh giá. Mọi bản sửa của cùng lô phải cùng một nhóm. Không dùng lô đánh giá để xây kho tham khảo hay điều chỉnh cách đọc. Nếu chưa đủ số lô, ghi số thực và giới hạn.
4. So sánh trên cùng bộ hồ sơ bằng hai lượt có và không có lịch sử. Đo thời gian đến phát hiện hữu ích đầu tiên, số sai lệch có bằng chứng, số cảnh báo thừa, số lỗi bỏ sót và số trường phải sửa tay. Người nghiệp vụ lập đáp án đối chiếu độc lập.
5. Chỉ mở rộng khi không lộ dữ liệu chéo khách hàng, truy được nguồn mọi cảnh báo lịch sử và cải thiện thời gian hoặc độ chính xác mà không làm tăng lỗi nghiêm trọng bỏ sót. Đánh giá riêng theo mẫu tài liệu, kể cả scan và Excel cũ.

## Cách dùng dự kiến

- Chọn khách hàng đã xác minh trước khi tra lịch sử. Giới hạn quyền theo khách hàng ngay từ truy vấn, kể cả khi tìm gần đúng. Nếu chưa xác định được khách hàng, chỉ kiểm chứng từ hiện tại.
- Tra chính xác mã hàng và model trước. Bảo toàn số 0 đầu. Nếu có nhiều kết quả khác nhau, hiển thị các bản ghi để xem xét, không chọn theo số đông. Kết quả gần đúng chỉ là gợi ý.
- Ví dụ giả lập với mã 000P, ba lô cũ ghi PCS và lô mới ghi SET. Hiển thị hai giá trị kèm nguồn và yêu cầu kiểm quy cách đóng bộ. Không tự sửa đơn vị, chọn mã HS hoặc công nhận hồ sơ đủ điều kiện.
- Khi rút lại một nguồn, loại cả các bản dẫn xuất khỏi kết quả tra cứu và đánh dấu kết quả cũ cần xem lại. Giữ quyền sửa, xóa và nhật ký thay đổi cục bộ.
- Chỉ cân nhắc huấn luyện riêng cho các lỗi lặp lại đã đo được sau thử nghiệm. Cần xác định rõ phạm vi dữ liệu, quyền sử dụng, cách ẩn thông tin, nơi xử lý và quy trình gỡ bỏ trước khi tạo tập huấn luyện. Không gửi kho dữ liệu cho dịch vụ bên ngoài theo mặc định.
