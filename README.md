# sSQL

Công cụ làm việc với Oracle SQL và PL/SQL trên Windows và Ubuntu, cách dùng quen thuộc với người dùng PL/SQL Developer, kèm phần giám sát database kiểu Toad.

*sSQL is a free desktop client for Oracle SQL and PL/SQL on Windows and Ubuntu: SQL and program windows, an object browser, a test window and live database monitoring. The interface is in Vietnamese.*

![Giao diện sSQL](docs/giao-dien.png)

- **SQL Window**: chạy từng câu hoặc cả đoạn, biến thay thế và biến bind, Explain Plan, xuất Excel/CSV, bản nháp tự lưu.
- **Program Window**: sửa và biên dịch package, procedure, function, trigger, type; lỗi hiện ngay dưới dòng sai.
- **Test Window**: chạy thử một thủ tục với tham số nhập vào, xem kết quả trả về và dbms_output.
- **Object Browser**: bảng, view, package, index, database link, queue, job, Java… của mọi schema được phép xem.
- **Giám sát**: phiên, khóa, SQL nặng, I/O, tablespace, undo/temp, redo, alert log.

## Cài đặt

### Windows

Cần Windows 10 (bản 1809) trở lên, 64-bit. Vào trang [Releases](../../releases/latest), tải file `sSQL-…-setup.exe` rồi chạy, không cần quyền quản trị. Không muốn cài thì tải file `sSQL-…-windows.zip`, giải nén ra một thư mục và mở `sSQL.exe`.

File chưa có chữ ký số nên lần đầu Windows có thể hiện "Windows protected your PC". Khi đó bấm **More info** rồi **Run anyway**. Muốn chắc file tải về còn nguyên vẹn thì so với `SHA256SUMS.txt` ở cùng trang.

### Ubuntu

Cần Ubuntu 22.04 trở lên, 64-bit:

```bash
git clone https://github.com/linhhk-dot/ssql.git
cd ssql
bash install.sh
```

Máy không có git thì bấm nút **Code** > **Download ZIP** ở đầu trang, giải nén, mở terminal trong thư mục đó rồi chạy lệnh cuối.

Không cần sudo. Ứng dụng nằm ở `~/.local/share/ssql`, lối tắt có tên sSQL trong menu ứng dụng. Mở từ terminal thì gõ `ssql`. Cập nhật thì chạy `git pull` rồi `bash install.sh`; Ubuntu nâng phiên bản Python thì chạy lại `bash install.sh`. Gỡ bằng `bash uninstall.sh`.

### Dữ liệu nằm ở đâu

| | Windows | Ubuntu |
| --- | --- | --- |
| Danh sách kết nối, cài đặt | `%APPDATA%\ssql` | `~/.config/ssql` |
| Bản nháp, nhật ký lỗi, Instant Client | `%LOCALAPPDATA%\ssql` | `~/.local/share/ssql` |
| Mật khẩu (chỉ khi chọn lưu) | Windows Credential Manager | GNOME Keyring |

Gỡ ứng dụng thì danh sách kết nối, bản nháp, mật khẩu đã lưu và Instant Client vẫn còn, cài lại là dùng tiếp.

## Kết nối

Nhập host, port và SID hoặc service name; hoặc chọn `tnsnames.ora` rồi chọn tên. Ứng dụng tìm file này trong thư mục cài đặt ở bảng trên, rồi tới `TNS_ADMIN` và `ORACLE_HOME/network/admin`. Trên Windows nó xem thêm các bản Oracle Client đã cài, trên Ubuntu xem thêm `~/.oracle/`, thư mục nhà và `/etc/`. File ở chỗ khác thì bấm "Chọn file…". Dòng `IFILE=` trỏ sang file khác cũng được đọc.

Nút "Kiểm tra kết nối" đăng nhập thử một lần rồi ngắt ngay, và báo đang tới database nào, trên máy nào. Nó không lưu gì và không ảnh hưởng kết nối đang mở.

## Giám sát database

Bấm "Giám sát" trên thanh công cụ (Ctrl+M). Cửa sổ này dùng một phiên riêng, không đụng tới giao dịch đang làm.

| Trang | Xem được |
| --- | --- |
| Tổng quan | Biểu đồ phiên đang hoạt động theo loại chờ, CPU, đọc ghi đĩa, commit, redo; danh sách điều cần chú ý |
| Phiên, Tiến trình | Ai đang làm gì, chờ gì, câu SQL và kế hoạch chạy, khóa, cursor, thống kê |
| Khóa | Cây phiên chặn và phiên bị chặn, đối tượng đang bị khóa. Chỉ tính khóa thật, không tính truy vấn song song chờ tiến trình con hay phiên chờ đọc đĩa |
| SQL nặng | 50 câu nặng nhất theo thời gian, CPU, đọc đĩa… |
| I/O | Tốc độ và thời gian đọc ghi, theo thời gian và theo từng datafile |
| Tablespace | Mức dùng, datafile, đối tượng chiếm chỗ nhiều nhất |
| Undo và Temp, Redo và Archive | Phiên đang giữ undo/temp, số lần chuyển log theo giờ, vùng khôi phục (FRA) |
| Tác vụ dài, Tham số, Alert log | Tiến độ việc đang chạy, tham số, nhật ký của database |

Các lệnh có thể chạy: ngắt phiên, thêm datafile/tempfile, đổi cỡ file, đặt tự tăng cỡ, tạo tablespace. Hộp thoại luôn hiện nguyên câu lệnh trước khi chạy, với PROD thì hỏi thêm một lần. Kết nối đặt "Chỉ đọc" thì không chạy được lệnh nào.

User cần quyền xem các view hệ thống: `grant select_catalog_role to <user>;` (hoặc user DBA). Các lệnh thì cần thêm `ALTER SYSTEM`, `ALTER TABLESPACE`, `ALTER DATABASE` hoặc `CREATE TABLESPACE` tương ứng. Không dùng tính năng nào phải mua thêm giấy phép Diagnostics/Tuning Pack (AWR, ASH).

## Tự kiểm tra

Trợ giúp > "Tự kiểm tra trên database này…" chạy thử mọi truy vấn của ứng dụng trên database đang kết nối rồi báo mục nào chưa đúng, mục nào thiếu quyền. Mặc định chỉ đọc. Có thể chọn thử cả phần ghi: ứng dụng tạo một bảng, một package và một trigger tên `SSQL_THU_…` trong schema của user, thử xong thì xóa. Phần này cũng gửi các lệnh thêm datafile, đổi cỡ file, tạo tablespace và ngắt phiên nhưng với tên không có thật, để biết Oracle có hiểu câu lệnh không mà không đổi gì; alert log có thể ghi vài dòng lỗi mang tên `SSQL_THU_…`. Nên chạy một lần với mỗi phiên bản Oracle, có mục chưa đúng thì bấm "Sao chép kết quả" để gửi đi.

## Giao diện

Phong cách Redwood, mặc định nền sáng. Nút mặt trăng/mặt trời ở góc trên bên phải đổi sáng/tối; trong Công cụ > Cài đặt còn có lựa chọn theo hệ thống. Chữ dùng Segoe UI trên Windows và Noto Sans trên Ubuntu, vì font mặc định Ubuntu Sans thiếu nhiều chữ tiếng Việt. Hình minh họa và biểu tượng là tự vẽ, không dùng logo hay hình của Oracle.

## Phím tắt

| Phím | Việc |
| --- | --- |
| Ctrl+L | Kết nối |
| Ctrl+N / Ctrl+Shift+N | SQL Window / Test Window mới |
| F8 | Chạy câu lệnh tại con trỏ hoặc phần đang chọn; biên dịch trong Program Window |
| Shift+Esc | Dừng câu lệnh |
| F5 | Explain Plan |
| F10 / Shift+F10 | Commit / Rollback |
| Ctrl+Space | Gợi ý tên bảng, cột, thủ tục |
| Ctrl+F, F3 | Tìm và thay thế, tìm tiếp |
| Ctrl+/ | Bật/tắt chú thích |
| Ctrl+B | Ẩn/hiện Object Browser |
| Ctrl+M | Mở cửa sổ Giám sát |
| Ctrl+Shift+T | Mở lại tab SQL vừa đóng |

## Những điều nên biết

- **Không tự commit.** Thanh công cụ hiện nhãn "Chưa commit" khi có thay đổi. Câu DDL thì Oracle luôn tự commit, nên ứng dụng hỏi trước nếu còn thay đổi đang chờ.
- **Hai phiên cho mỗi kết nối.** Một phiên chạy SQL và Test, một phiên đọc danh mục và biên dịch, nên biên dịch package không commit nhầm dữ liệu đang sửa. Lần đầu xem câu lệnh DDL thì mở thêm phiên thứ ba, vì trên database lớn việc này có thể mất nửa phút. Có thể bật phiên riêng cho từng SQL Window trong Cài đặt.
- **Object Browser liệt kê hết**, không giới hạn số tên. Số trong ngoặc là số đối tượng của nhánh, theo ô lọc nếu đang lọc; nhánh dài thì tải dần, còn dấu "…" là chưa tải xong. Muốn nhảy tới một tên thì bấm vào danh sách rồi gõ mấy chữ đầu.
- **Database link, queue và job** mở ra được để xem nơi đến, bảng của queue, lịch và lần chạy gần nhất. Nhánh Jobs là việc của DBMS_SCHEDULER, từ Oracle 19 gồm cả việc tạo bằng DBMS_JOB. Link và queue của schema khác chỉ hiện đủ khi user có quyền xem view DBA. Muốn xem đồ dùng chung (public synonym, public database link) thì chọn schema PUBLIC. Java class chỉ xem được tên, vì database không giữ mã nguồn của nó.
- **Biên dịch an toàn khi dùng chung UAT.** Nếu mã trên database đã bị người khác đổi từ lúc mở, ứng dụng hỏi trước khi ghi đè.
- **Ký tự hỏng hiện là �.** Vài view hệ thống của Oracle cắt chữ theo byte, có khi trúng giữa một chữ có dấu; dữ liệu nhập sai bảng mã cũng bị như vậy. Phần còn lại vẫn đọc bình thường. Mã nguồn có ký tự như thế thì ứng dụng hỏi trước khi biên dịch, vì biên dịch là ghi � đè lên bản gốc.
- **Chế độ chỉ đọc** (trong hộp thoại kết nối) chặn mọi lệnh ngoài SELECT ở phía ứng dụng. Đây không thay cho phân quyền trên database: một hàm được gọi trong SELECT vẫn chạy mã của nó.
- **Mật khẩu** chỉ được lưu khi chọn lưu, và nằm trong khóa hệ thống chứ không ở file cấu hình.
- Nội dung SQL Window chưa lưu được giữ trong file `nhap-1.json` ở thư mục dữ liệu và mở lại ở lần sau. Mở hai cửa sổ ứng dụng cùng lúc thì mỗi cửa sổ có file riêng.
- Ứng dụng gặp lỗi lạ thì báo trên màn hình và ghi chi tiết vào `loi.log` ở thư mục dữ liệu.

## Khi nào cần Oracle Instant Client

Mặc định ứng dụng nối thẳng tới Oracle, không cần cài thêm gì, với database từ 12.1. Cần Instant Client khi gặp một trong ba lỗi:

| Lỗi | Lý do |
| --- | --- |
| DPY-3010 | Database cũ hơn 12.1 |
| DPY-3015 | Mật khẩu của user lưu kiểu 10G |
| DPY-3001 | Máy chủ bắt buộc mã hóa đường truyền (Native Network Encryption) |

Tải Instant Client **bản 19**, gói Basic, từ trang của Oracle ([Windows x64](https://www.oracle.com/database/technologies/instant-client/winx64-64-downloads.html), [Linux x64](https://www.oracle.com/database/technologies/instant-client/linux-x86-64-downloads.html)) và giải nén. Đặt thư mục `instantclient_19_xx` vào thư mục dữ liệu (`%LOCALAPPDATA%\ssql` hoặc `~/.local/share/ssql`) thì ứng dụng tự nhận; đặt chỗ khác thì chọn trong Công cụ > Cài đặt. Sau đó mở lại ứng dụng.

- Khi đã có Instant Client, chế độ "Tự chọn" luôn dùng nó.
- Bản 19 nối được database từ 11.2; bản 21 chỉ từ 12.1, bản 23 chỉ từ 19.
- Windows cần thêm [Visual C++ Redistributable](https://learn.microsoft.com/cpp/windows/latest-supported-vc-redist) bản x64, Ubuntu cần gói `libaio1t64` (`libaio1` trên bản cũ hơn 24.04).
- Nhật ký lỗi kết nối của Instant Client nằm ở `oracle/sqlnet.log` trong thư mục dữ liệu.

## Phát triển

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt pytest
.venv/bin/python -m ssql
.venv/bin/python -m pytest
```

Trên Windows thay `.venv/bin/` bằng `.venv\Scripts\`. Cả bộ test vẽ ngầm, không hiện gì lên màn hình và không cần database. Trước khi phát hành thì chạy thêm một lượt với đúng font và cách xếp nút của GNOME, vì có lỗi chỉ lộ ra ở đó:

```bash
QT_QPA_PLATFORMTHEME=gtk3 .venv/bin/python -m pytest
```

- `ssql/core`: tách câu lệnh, biến thay thế, tnsnames, lỗi biên dịch, xuất file. Không phụ thuộc giao diện hay database.
- `ssql/db`: `backend.py` là chỗ duy nhất gọi driver; muốn thêm cách kết nối khác thì viết thêm một `Backend`. `monitor.py` là các câu truy vấn giám sát, `selfcheck.py` là các mục tự kiểm tra.
- `ssql/ui`: giao diện PyQt6, phần giám sát ở `ssql/ui/monitor`.
- `ssql/system.py`: mọi chỗ Windows và Linux làm khác nhau. Chỗ khác không tự hỏi đang chạy trên hệ nào, trừ font và Instant Client.
- `packaging/windows`: đóng gói cho Windows bằng PyInstaller và Inno Setup, chạy `py packaging/windows/build.py` trên máy Windows.
- `tests/fake.py`: database giả cho test giao diện. `tests/oracle_views.py`: cột của các view Oracle theo tài liệu, để bắt lỗi viết sai tên cột.

## Báo lỗi

Mở một [issue](../../issues), ghi phiên bản sSQL, phiên bản Oracle và cách làm lại lỗi. Có kết quả "Tự kiểm tra" hoặc `loi.log` thì dán kèm, nhưng nhớ xóa tên máy chủ, tên database và dữ liệu riêng trước.

## Giấy phép

sSQL là phần mềm tự do theo [GPL-3.0](LICENSE): ai cũng được dùng, sửa và chia sẻ, phát hành bản đã sửa thì phải kèm mã nguồn theo cùng giấy phép. Phần mềm không kèm bảo hành nào. Các thư viện sử dụng và giấy phép của chúng nằm ở [THIRD-PARTY.md](THIRD-PARTY.md).

sSQL là dự án độc lập. Oracle, PL/SQL Developer và Toad là nhãn hiệu của chủ sở hữu tương ứng, không liên kết với dự án này.
