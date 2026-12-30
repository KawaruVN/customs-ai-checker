# Sử dụng Customs AI Checker V1 trên máy local

Chạy ứng dụng theo [README](../README.md) và mở [trang làm việc](http://127.0.0.1:8000/).
Ứng dụng chỉ phục vụ qua địa chỉ loopback.

## Kiểm nhanh một lô

Tại trang đầu, chọn hoặc kéo thả tệp vào từng ô **Invoice**, **Packing List**,
**Vận đơn**, **Arrival Notice**, **Xuất xứ** và **Tờ khai ECUS**. Bấm
**Kiểm tra ngay** khi đã chọn xong. Có thể bắt đầu với chỉ một Invoice.
Mỗi lượt nhận tối đa 20 tệp PDF, Word (.docx), XLS hoặc XLSX với tổng dung lượng mặc định 50 MB.
Để sửa ô, bấm × cạnh tên tệp rồi thêm lại. Bấm **Bỏ chọn tất cả** trước khi đổi lô.

- Hệ thống dùng ô đã chọn để đọc và báo khi nội dung không đủ căn cứ.
  Nhiều bản Invoice, Packing List, vận đơn hoặc AN trong cùng ô sẽ không được tự gộp.
- Với Invoice, Packing List, vận đơn và AN dạng PDF, các trang thiếu chữ được đọc
  bằng OCR trên máy. Windows OCR được thử trước, sau đó là RapidOCR nếu có cài đặt.
  Trang khổ lớn được thu nhỏ trong giới hạn kết xuất. Kiểm tra lại bản gốc nếu
  ảnh mờ, có trang không đọc được hoặc nhãn và giá trị nằm cách xa nhau.
- Có thể chọn riêng AN. Hệ thống hiển thị số vận đơn, số kiện, trọng lượng
  cả bì, ngày đến và các nhãn nhận diện được, kể cả khi chưa xác định phương thức.
  Trọng lượng tính cước không thay thế trọng lượng cả bì.
- Word được đọc thử theo đoạn văn và dòng bảng trong thân tài liệu. Chưa hỗ trợ
  .doc đời cũ, trường động, đầu trang, chân trang và hình nhúng. Không mở macro.
  Chọn **Xem chữ đọc được** để xem trích đoạn cục bộ (tối đa 100 phần, 24.000 ký tự).
- Giá trị OCR, Word và AN chưa xác minh chỉ để đối chiếu sơ bộ. Các con số trùng
  nhau không xác nhận cùng lô. Không dùng kết quả đọc thử để thay dữ liệu khai báo.
- Xem phép nhân, cộng trên Invoice và đối chiếu lượng với Packing List khi có
  tham chiếu và cặp dòng rõ ràng. Với B/L hoặc AWB và AN, xem số vận đơn,
  kiện và trọng lượng có đơn vị. Chưa hỗ trợ xác minh vận tải đường bộ.
- Ô ECUS nhận một bảng kê, một bản in Excel hoặc cả hai của cùng tờ khai.
  Có thể so tổng cùng tiền tệ với hóa đơn. Chưa ghép từng dòng tờ khai với Invoice.
- Ô C/O đọc số tham chiếu. Với bản scan Form E, chọn **Đọc thêm C/O scan trên máy**
  rồi đối chiếu ảnh gốc. Không kết luận về ưu đãi.

Kết quả chỉ bao gồm các phép kiểm được hiển thị. Tệp được xử lý tạm trên máy,
không tạo hồ sơ, không gọi AI bên ngoài và không dùng để huấn luyện.
Thay đổi tệp hoặc mở một hồ sơ sẽ xóa kết quả nhanh trên màn hình.
Để xác minh phạm vi, phiên bản, nguồn bắt buộc và lưu báo cáo, dùng quy trình dưới đây.

## Hồ sơ lưu trên máy

Ở **Hồ sơ lô hàng**, tìm theo tên hoặc mã lô, lọc theo phương thức và tiến độ.
Danh sách hiển thị tối đa 1.000 hồ sơ tạo gần nhất, mỗi trang 10 hồ sơ.
Nếu hai lô trùng tên, kiểm tra mã lô, phương thức và ngày tạo trước khi tiếp tục.
Số tệp và số phiên bản chỉ cho biết tiến độ nhập liệu.

1. Chọn **Tạo hồ sơ mới**, nhập tên, chọn **Hàng không** hoặc **Đường biển**.
   Ở **Chứng từ**, chọn hoặc kéo thả Commercial Invoice, Packing List, AWB
   hoặc B/L và Arrival Notice (AN), rồi bấm **Tải tệp lên** và **Trích xuất chứng từ**.
2. Mở từng chứng từ để xem giá trị, dữ liệu gốc, trang PDF hoặc ô Excel và các vấn
   đề trích xuất. Ở **Xác minh nguồn**, nhập tên người thực hiện, xác nhận phạm vi
   lô, cấp chứng từ và bản đang có hiệu lực. Nếu
   dùng bản mới thay bản cũ, chọn **Loại bản này khỏi hồ sơ** và ghi căn cứ.
   Có thể đưa bản cũ vào lại để review. Sau khi trích xuất lại, xác nhận lại các
   bản trích xuất vừa thay đổi.
3. Ở **Tờ khai**, nhập các giá trị và dòng hàng. Dùng ô tìm để lọc theo số dòng,
   mã, mô tả và HS. Với một hóa đơn, nhập số dòng gốc của hóa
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
5. Bấm **Lưu bản nháp**, rồi **Chạy kiểm tra**. Ở **Kết quả kiểm tra**, xem riêng tuân thủ tờ khai,
   đối soát chứng từ và trạng thái sẵn sàng. `NOT_CHECKED` ở trường trọng yếu dẫn
   đến `BLOCK`. Xem dữ liệu nguồn, lý do và hành động tiếp theo, rồi lưu phiên bản
   sửa và kiểm tra lại. Bấm tên tệp trong báo cáo để xem bằng chứng nguồn.
   Có thể tải báo cáo JSON hoặc Excel và xem lịch sử. Excel có các sheet Tổng
   quan, Kiểm tra và Bằng chứng. Báo cáo cũ hiển thị trạng thái hiện tại là `BLOCK`.
   Nếu sửa bản nháp, hãy lưu trước khi kiểm tra hoặc tải báo cáo. Khi phiên bản
   khác với bản đang xem, đọc lại bản đã lưu rồi kiểm tra lại.
   Mở **Lịch sử** để xem thời điểm và người thực hiện từng thao tác được ghi nhận.

### Tìm và xử lý sai lệch

Chọn **Vấn đề trọng yếu**, nhập tên chỉ tiêu, mã hoặc số dòng. Mở cột **Bằng chứng**
để xem giá trị gốc, tệp và vị trí. Chọn **Xem tờ khai** để trở về trường cần sửa
khi đã xác định được tham chiếu. Khi phải đọc lại tệp, hãy lưu phần đang sửa
trước. Bản trích xuất mới có thể cần xác minh lại.

Ví dụ, nếu hóa đơn và phiếu đóng gói đều ghi 2 chiếc nhưng khai 3 chiếc,
đối soát hai chứng từ có thể đạt trong khi tờ khai và toàn bộ hồ sơ bị chặn.
Nếu hai nguồn khác nhau, hệ thống giữ sai lệch và chưa đưa ra số bắt buộc
cho dòng đó. Xem kết quả tổng thể trước khi quyết định sử dụng báo cáo.

Khi có dòng thiếu, các cặp Invoice và Packing List đã ghép chắc chắn vẫn
được đối chiếu riêng. Ví dụ, thiếu dòng 45 không xóa lỗi số lượng trên dòng 12.
Nếu nhập hai ngày cho cùng một số hóa đơn hoặc thừa dấu `=`, hãy sửa nội dung
trước khi lưu. Một hóa đơn duy nhất có thể nhập ngày theo dạng `YYYY-MM-DD`.

### Xem trước dòng hàng từ Excel tờ khai

Ở **Chứng từ**, tải bảng kê Excel hoặc bản in Excel của tờ khai nhập khẩu. Ở **Tờ khai**,
mở **Nhập dòng hàng từ Excel tờ khai** và chọn **Đối chiếu và xem trước**.
Khi chọn cả hai tệp, ứng dụng so sánh theo STT và số dòng được in trên tờ khai.
Kiểm tra đúng lô và phiên bản bằng chứng từ gốc. Hai bảng có cùng số dòng
chưa đủ để xác định chúng thuộc cùng một lô.

Hai mẫu hỗ trợ thử nghiệm gồm bảng kê có STT, tên hàng, mã HS, xuất xứ,
lượng, đơn vị tính, trị giá hóa đơn, mã tiền đơn giá và bản in có nhãn
`Tờ khai hàng hóa nhập khẩu`, số tờ khai, tổng số dòng và từng khối `<NN>`.
Chỉ dùng một trang tính có dữ liệu hiển thị trong mỗi tệp. Bố cục khác, dòng
thiếu, trùng, ô công thức hoặc cột ẩn có thể khiến ứng dụng từ chối nhập.

Xem tên trang tính, tọa độ và nội dung gốc ở từng ô. Khi dấu phân cách trên
bản in chưa rõ, ứng dụng chỉ đề xuất số từ ô số độc lập trong bảng kê nếu
hai cách ghi có thể tương ứng. Hãy kiểm tra cảnh báo trước khi xác nhận.
Xung đột sẽ chặn điền dữ liệu. Không ghi đè bản nháp đã có dòng hàng.

Chỉ xác nhận dùng STT làm số dòng hóa đơn khi đã kiểm tra liên kết từng dòng.
Nếu chưa xác định, nhập tham chiếu hóa đơn thủ công. Ghi căn cứ sử dụng tệp
tờ khai trong phần chứng từ chưa đưa vào đối soát nguồn. Bản xem trước có thể
mở lại từ tệp đã tải. Bản nháp chỉ lưu giá trị người dùng xác nhận dưới dạng
`MANUAL`. Tọa độ ô nằm trong bản xem trước, không gắn vào trường nhập tay.
Chức năng này chưa thay thế quy trình duyệt mẫu nhập chính thức của TASK-017.

### C/O Form E

Với C/O Form E bản scan, mở tệp PDF trong danh sách chứng từ và chọn **Đọc C/O
scan**. Trên Windows, chức năng dùng bộ OCR tiếng Anh của Windows và RapidOCR
cục bộ. Cài phần phụ thuộc OCR trong môi trường Python của ứng dụng bằng
`python -m pip install -e ".[vision]"`. Chỉ số C/O trùng giữa hai bộ đọc trên
các trang chứng nhận mới được dùng để đối chiếu. Khi hai lượt đọc toàn trang
cho số khác nhau và định vị được đúng vùng số, ứng dụng đọc lại riêng vùng đó
ở độ phân giải cao hơn. Giao diện giữ cả hai lần đọc theo từng trang. Nếu vẫn
thiếu bằng chứng hoặc còn bất đồng, kết quả cần xem lại.
Ngày cấp chỉ hiển thị là đã xác minh khi hai bộ đọc thống nhất. Khi cột bên cạnh
làm gián đoạn thứ tự đọc, ứng dụng có thể đọc lại vùng ngày ngay trên dòng chữ ký
của cơ quan chứng nhận trong ô 12. Hai bộ đọc phải cùng khớp với ngày đã đọc
trên trang. Trang hướng dẫn được tách riêng khỏi các trang chứng nhận.

Kết quả còn cờ xem lại ở nguồn sẽ tiếp tục chặn hồ sơ sau khi lưu. Với vận đơn
scan, ứng dụng chỉ dùng loại vận đơn và đơn vị trọng lượng đã lưu từ bằng chứng
OCR đối chiếu. Bản trích xuất scan cũ thiếu bằng chứng này cần trích xuất lại.
Với tệp XLS, ô công thức có số lưu sẵn vẫn là ô công thức và cần được xem lại
nếu liên quan đến giá trị đang dùng.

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
Invoice PDF có lớp chữ có thể cung cấp dòng hàng khi bảng có đủ nhãn cột,
dòng đánh số liên tục và tổng tiền in trên chứng từ. Giá trị từng dòng giữ trang
nguồn. Chênh lệch giữa số lượng, đơn giá, thành tiền hoặc tổng in cần người dùng
xem lại. Bảng không xác lập được bố cục vẫn cần kiểm tra thủ công.

Giới hạn hiện tại gồm bảng dòng hàng từ Packing List PDF hoặc PDF scan, trích
xuất tờ khai PDF/OCR, hồ sơ đường bộ, gộp nhiều vận đơn hoặc AN cấp master/house,
cộng gộp Packing List tách lô, xác quyết quan hệ
container–seal, thuế suất và các kịch bản cần danh mục chuyên ngành. Kiểm tra
trọng lượng tịnh so sánh số liệu có cùng phạm vi và đơn vị giữa AN và Packing List
khi cả hai cung cấp. Hệ thống cũng kiểm tra trọng lượng tịnh không vượt cả bì
trên cùng chứng từ và kiểm tra hình thức mã HS
được khai. Quyết định phân loại HS và nội dung pháp lý do người có chuyên môn phụ
trách. Kiểm chứng với chứng từ thực đã khử định danh còn chờ dữ liệu được phép
sử dụng và đánh giá độc lập.
