**Developer preview** · [Installation guide](https://github.com/chuckgu/vdb/blob/main/docs/install.md) · [한국어](https://github.com/chuckgu/vdb/blob/main/docs/README.ko.md)

Choose the asset for your operating system and processor. Use `arm64` for Apple silicon or other ARM64 CPUs and `x86_64` for Intel or AMD. The VDB archives include Z3 and five example models. The GitHub source archives require a build.

Check the download against `SHA256SUMS`, extract the entire folder and open a terminal there. Keep the executables together. No Rust, Python or separate Z3 installation is needed.

| System | First command |
| --- | --- |
| macOS 15+ or Linux with glibc and libstdc++ | `./vdb demo shop.redb` |
| Windows PowerShell | `.\vdb.exe demo shop.redb` |

Expect `"available":6` and `"reopened":true`. Use a fresh filename for another run. The builds have no VDB publisher signature or Apple notarization. Only open trusted database files.
