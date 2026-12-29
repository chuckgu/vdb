VDB | Embedded database with verified actions
https://github.com/chuckgu/vdb

Extract the entire archive to a writable folder you control. Open a terminal
there and keep VDB and Z3 together. Use a new database filename each time.

macOS / Linux
    ./vdb demo shop.redb
    ./vdb vdl-audit shop.redb
    ./vdb compile examples/domains/logistics.json

Windows PowerShell
    .\vdb.exe demo shop.redb
    .\vdb.exe vdl-audit shop.redb
    .\vdb.exe compile examples/domains/logistics.json

The demo ships 4 of 10 units, rejects a request for 7 and reopens the file
with 6 units left. Try --help for CLI commands. Only open trusted files.
Opening the demo for JSON Lines requires --caller-file with host-managed
claims. A shipping example is {"id":7,"role":"shipping"}. Never let an agent
choose the claims or command line. See the caller guide for role examples.
https://github.com/chuckgu/vdb/blob/main/docs/access.md

This developer preview uses local storage. Back up your data regularly.

압축을 모두 푼 폴더에서 운영체제에 맞는 명령을 실행하세요.
데모는 재고 10개에서 4개를 출고하고 추가 7개 요청을 거절합니다.
DB를 다시 열면 6개가 남아 있습니다. 다시 실행할 때는 새 파일명을 쓰세요.
https://github.com/chuckgu/vdb/blob/main/docs/README.ko.md

See LICENSE for VDB and licenses/ for Z3 and Rust dependencies.
Windows packages also include Microsoft's Visual C++ runtime files distributed
with Z3. These remain subject to Microsoft's terms.
https://learn.microsoft.com/cpp/windows/redistributing-visual-cpp-files
