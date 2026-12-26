// crypto_cli.cpp - C++ cryptanalysis helper for debug-agent.
// Build (MSVC): call vcvars64.bat && cl /O2 /MT /std:c++17 /EHsc crypto_cli.cpp /Fe:crypto_cli.exe
//
// Protocol:
//   crypto_cli.exe hill-bytes [max_k]
//   stdin: first line = ciphertext (base64/hex/raw, no newlines inside)
//          rest of stdin = prompt/question text (UTF-8)
//   stdout on success:
//      OK\n
//      <block_size>\n
//      <alignment>\n
//      <offset>\n
//      <crib>\n
//      <chinese_chars>\n
//      <plaintext raw bytes>
//   stdout on failure:
//      ERR\n<error message>
#define _CRT_SECURE_NO_WARNINGS
#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <iostream>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif
#include <string>
#include <unordered_set>
#include <utility>
#include <vector>

using namespace std;
using Clock = chrono::steady_clock;

static int mod256(int x) {
    x %= 256;
    if (x < 0) x += 256;
    return x;
}

static bool is_space(unsigned char c) {
    return c == ' ' || c == '\t' || c == '\r' || c == '\n' || c == '\f' || c == '\v';
}

static int b64val(unsigned char c) {
    if (c >= 'A' && c <= 'Z') return c - 'A';
    if (c >= 'a' && c <= 'z') return c - 'a' + 26;
    if (c >= '0' && c <= '9') return c - '0' + 52;
    if (c == '+' || c == '-') return 62;
    if (c == '/' || c == '_') return 63;
    return -1;
}

static bool decode_base64(const string& s, string& out) {
    out.clear();
    int val = 0, valb = -8;
    for (unsigned char c : s) {
        if (is_space(c) || c == '=') continue;
        int d = b64val(c);
        if (d < 0) return false;
        val = (val << 6) + d;
        valb += 6;
        if (valb >= 0) {
            out.push_back((char)((val >> valb) & 0xFF));
            valb -= 8;
        }
    }
    return !out.empty();
}

static bool decode_hex(const string& s, string& out) {
    if (s.size() < 32 || (s.size() % 2) != 0) return false;
    out.clear();
    for (size_t i = 0; i < s.size(); i += 2) {
        auto h = [](char c) -> int {
            if (c >= '0' && c <= '9') return c - '0';
            if (c >= 'a' && c <= 'f') return c - 'a' + 10;
            if (c >= 'A' && c <= 'F') return c - 'A' + 10;
            return -1;
        };
        int a = h(s[i]), b = h(s[i + 1]);
        if (a < 0 || b < 0) return false;
        out.push_back((char)((a << 4) | b));
    }
    return true;
}

static void append_utf8(string& out, uint32_t cp) {
    if (cp <= 0x7F) out.push_back((char)cp);
    else if (cp <= 0x7FF) {
        out.push_back((char)(0xC0 | (cp >> 6)));
        out.push_back((char)(0x80 | (cp & 0x3F)));
    } else if (cp <= 0xFFFF) {
        out.push_back((char)(0xE0 | (cp >> 12)));
        out.push_back((char)(0x80 | ((cp >> 6) & 0x3F)));
        out.push_back((char)(0x80 | (cp & 0x3F)));
    } else {
        out.push_back((char)(0xF0 | (cp >> 18)));
        out.push_back((char)(0x80 | ((cp >> 12) & 0x3F)));
        out.push_back((char)(0x80 | ((cp >> 6) & 0x3F)));
        out.push_back((char)(0x80 | (cp & 0x3F)));
    }
}

// Decode UTF-8; return false on malformed sequence.
static bool utf8_decode_one(const string& s, size_t& i, uint32_t& cp) {
    if (i >= s.size()) return false;
    unsigned char c = (unsigned char)s[i];
    if (c < 0x80) { cp = c; i += 1; return true; }
    int need = 0;
    if ((c & 0xE0) == 0xC0) { cp = c & 0x1F; need = 1; }
    else if ((c & 0xF0) == 0xE0) { cp = c & 0x0F; need = 2; }
    else if ((c & 0xF8) == 0xF0) { cp = c & 0x07; need = 3; }
    else return false;
    if (i + need >= s.size()) return false;
    for (int k = 1; k <= need; ++k) {
        unsigned char cc = (unsigned char)s[i + k];
        if ((cc & 0xC0) != 0x80) return false;
        cp = (cp << 6) | (cc & 0x3F);
    }
    // Reject overlong/out-of-range.
    if (need == 1 && cp < 0x80) return false;
    if (need == 2 && cp < 0x800) return false;
    if (need == 3 && cp < 0x10000) return false;
    if (cp > 0x10FFFF || (cp >= 0xD800 && cp <= 0xDFFF)) return false;
    i += need + 1;
    return true;
}

static bool utf8_stats(const string& s, int& chinese, int& printable, int& valid_codepoints) {
    chinese = 0; printable = 0; valid_codepoints = 0;
    size_t i = 0;
    while (i < s.size()) {
        uint32_t cp = 0;
        if (!utf8_decode_one(s, i, cp)) return false;
        valid_codepoints++;
        if (cp >= 0x4E00 && cp <= 0x9FFF) chinese++;
        if (cp == '\n' || cp == '\r' || cp == '\t' || (cp >= 0x20 && cp != 0x7F && !(cp >= 0x80 && cp <= 0x9F)))
            printable++;
    }
    return true;
}

// Extract runs of CJK codepoints (>=2 chars) from question text.
static vector<string> extract_cjk_runs(const string& text) {
    vector<string> runs;
    string cur;
    size_t i = 0;
    while (i < text.size()) {
        size_t start = i;
        uint32_t cp = 0;
        if (!utf8_decode_one(text, i, cp)) {
            if (!cur.empty()) { runs.push_back(cur); cur.clear(); }
            i = start + 1;
            continue;
        }
        if (cp >= 0x4E00 && cp <= 0x9FFF) {
            append_utf8(cur, cp);
        } else {
            if (cur.size() >= 6) runs.push_back(cur); // >=2 CJK chars
            cur.clear();
        }
    }
    if (cur.size() >= 6) runs.push_back(cur);
    return runs;
}

static vector<uint32_t> codepoints(const string& s) {
    vector<uint32_t> cps;
    size_t i = 0;
    while (i < s.size()) {
        uint32_t cp = 0;
        if (!utf8_decode_one(s, i, cp)) { cp = '?'; i++; }
        cps.push_back(cp);
    }
    return cps;
}

// Gauss-Jordan inverse modulo 256; returns false if no odd pivot (singular mod 2).
static bool inv_matrix256(const vector<vector<int>>& mat, vector<vector<int>>& inv) {
    int k = (int)mat.size();
    if (k <= 0) return false;
    vector<vector<int>> a(k, vector<int>(2 * k, 0));
    for (int i = 0; i < k; ++i) {
        for (int j = 0; j < k; ++j) a[i][j] = mod256(mat[i][j]);
        a[i][k + i] = 1;
    }
    for (int col = 0; col < k; ++col) {
        int piv = -1;
        for (int r = col; r < k; ++r) {
            if ((a[r][col] & 1) == 1) { piv = r; break; }
        }
        if (piv < 0) return false;
        if (piv != col) swap(a[col], a[piv]);
        int pv = a[col][col];
        // pv is odd -> invertible mod 256: pow(pv, -1, 256) by brute (256 small) or Euler
        int pinv = 1;
        for (int x = 1; x < 256; x += 2) {
            if (mod256(pv * x) == 1) { pinv = x; break; }
        }
        for (int c = 0; c < 2 * k; ++c) a[col][c] = mod256(a[col][c] * pinv);
        for (int r = 0; r < k; ++r) {
            if (r == col) continue;
            int fac = a[r][col];
            if (!fac) continue;
            for (int c = 0; c < 2 * k; ++c) a[r][c] = mod256(a[r][c] - fac * a[col][c]);
        }
    }
    inv.assign(k, vector<int>(k, 0));
    for (int i = 0; i < k; ++i)
        for (int j = 0; j < k; ++j)
            inv[i][j] = a[i][k + j];
    return true;
}

static bool hill_crack(const string& raw, const string& hint, int max_k, double time_limit_s, string& result_out) {
    using namespace std;
    int N = (int)raw.size();
    if (N < 16) return false;

    string q = hint;
    size_t pos = hint.rfind("问题：");
    if (pos != string::npos) q = hint.substr(pos + 9); // strlen("问题：") = 9 bytes
    else {
        pos = hint.rfind("问题:");
        if (pos != string::npos) q = hint.substr(pos + 7);
    }
    vector<string> runs = extract_cjk_runs(q);

    vector<int> ks;
    for (int k = 2; k <= max_k; ++k) if (N % k == 0) ks.push_back(k);
    sort(ks.begin(), ks.end(), [](int a, int b) {
        auto rank = [](int k) { return k == 4 ? 0 : (k == 2 ? 1 : 2); };
        if (rank(a) != rank(b)) return rank(a) < rank(b);
        return a < b;
    });

    auto t0 = Clock::now();
    auto elapsed = [&]() { return chrono::duration<double>(Clock::now() - t0).count(); };

    for (int k : ks) {
        if (elapsed() > time_limit_s) break;
        int nb = N / k;
        vector<vector<int>> C(nb, vector<int>(k, 0));
        for (int b = 0; b < nb; ++b)
            for (int j = 0; j < k; ++j)
                C[b][j] = (unsigned char)raw[b * k + j];

        // Precompute inverse of every invertible consecutive ciphertext window.
        vector<pair<int, vector<vector<int>>>> inv_windows;
        for (int j = 0; j + k <= nb; ++j) {
            vector<vector<int>> mat(k, vector<int>(k));
            for (int r = 0; r < k; ++r) mat[r] = C[j + r];
            vector<vector<int>> inv;
            if (inv_matrix256(mat, inv)) {
                inv_windows.push_back({j, inv});
            }
        }
        if (inv_windows.empty()) continue;

        int lmin = max(2, (k * k + 2) / 3);
        int lmax = lmin + 6;
        vector<string> phrases;
        unordered_set<string> seen;
        for (const string& run : runs) {
            vector<uint32_t> cps = codepoints(run);
            int L = (int)cps.size();
            if (L < lmin) continue;
            int hi = min(L, lmax);
            for (int len = lmin; len <= hi; ++len) {
                for (int i = 0; i + len <= L; ++i) {
                    string ph;
                    for (int t = 0; t < len; ++t) append_utf8(ph, cps[i + t]);
                    if (seen.insert(ph).second) phrases.push_back(ph);
                }
            }
        }
        // Common adjacent characters in Chinese prose: a longer crib is needed
        // when a short phrase is not aligned to enough full blocks for k>=4.
        const vector<string> exts = {"的","了","有","已","，","。","、","；","：","？","的行李","已经","共有","共","为","在","是","和","及"," "};
        const vector<string> pres = {"的","了","已","共","有","，","。","、"," ","（"};
        size_t base_n = phrases.size();
        for (size_t i = 0; i < base_n; ++i) {
            string base = phrases[i];
            for (const auto& e : exts) {
                string q2 = base + e;
                if (seen.insert(q2).second) phrases.push_back(q2);
            }
            for (const auto& p : pres) {
                string q2 = p + base;
                if (seen.insert(q2).second) phrases.push_back(q2);
            }
        }
        sort(phrases.begin(), phrases.end(), [](const string& a, const string& b) {
            if (a.size() != b.size()) return a.size() < b.size();
            return a < b;
        });
        if (phrases.size() > 900) phrases.resize(900);

        for (const string& ph : phrases) {
            if (elapsed() > time_limit_s) break;
            const string& pb = ph;
            int plen = (int)pb.size();
            for (int a = 0; a < k; ++a) {
                vector<vector<int>> pblocks;
                for (int p = a; p + k <= plen; p += k) {
                    vector<int> blk(k);
                    for (int t = 0; t < k; ++t) blk[t] = (unsigned char)pb[p + t];
                    pblocks.push_back(blk);
                }
                int M = (int)pblocks.size();
                if (M < k) continue;
                int tried = 0;
                for (int off = 0; off + k <= M; ++off) {
                    vector<vector<int>> P(k, vector<int>(k));
                    for (int r = 0; r < k; ++r) P[r] = pblocks[off + r];
                    vector<vector<int>> Pinv;
                    if (!inv_matrix256(P, Pinv)) continue;
                    tried++;
                    for (const auto& jw : inv_windows) {
                        int j = jw.first;
                        int base = j - off;
                        if (base < 0 || base + M > nb) continue;
                        // N = invC * P mod 256
                        vector<vector<int>> Nmat(k, vector<int>(k, 0));
                        const auto& invC = jw.second;
                        for (int r = 0; r < k; ++r) {
                            for (int c = 0; c < k; ++c) {
                                long long s = 0;
                                for (int t = 0; t < k; ++t) s += (long long)invC[r][t] * P[t][c];
                                Nmat[r][c] = mod256((int)(s & 0x7FFFFFFF));
                            }
                        }
                        bool ok = true;
                        for (int m = 0; m < M && ok; ++m) {
                            const auto& cb = C[base + m];
                            for (int c = 0; c < k; ++c) {
                                int s = 0;
                                for (int t = 0; t < k; ++t) s += cb[t] * Nmat[t][c];
                                if (mod256(s) != pblocks[m][c]) { ok = false; break; }
                            }
                        }
                        if (!ok) continue;
                        // Decrypt whole message.
                        string out;
                        out.resize((size_t)N);
                        for (int b = 0; b < nb; ++b) {
                            const auto& cb = C[b];
                            for (int c = 0; c < k; ++c) {
                                int s = 0;
                                for (int t = 0; t < k; ++t) s += cb[t] * Nmat[t][c];
                                out[(size_t)b * k + c] = (char)mod256(s);
                            }
                        }
                        int cn = 0, pr = 0, vc = 0;
                        if (!utf8_stats(out, cn, pr, vc)) continue;
                        double printable_ratio = out.empty() ? 0.0 : (double)pr / max(1, vc);
                        if (cn >= 5 || (printable_ratio >= 0.95 && vc >= 10)) {
                            result_out = to_string(k) + "\n" + to_string(a) + "\n" + to_string(off) + "\n" +
                                         ph + "\n" + to_string(cn) + "\n" + out;
                            return true;
                        }
                    }
                    if (tried >= 4) break;
                }
            }
        }
    }
    return false;
}

int main(int argc, char** argv) {
#ifdef _WIN32
    _setmode(_fileno(stdin), _O_BINARY);
    _setmode(_fileno(stdout), _O_BINARY);
#endif
    ios::sync_with_stdio(false);
    cin.tie(nullptr);
    if (argc < 2) {
        cout << "ERR\nusage: crypto_cli.exe hill-bytes [max_k]";
        return 1;
    }
    string cmd = argv[1];
    if (cmd != "hill-bytes") {
        cout << "ERR\nunknown command";
        return 1;
    }
    int max_k = 8;
    if (argc >= 3) max_k = atoi(argv[2]);
    if (max_k < 2) max_k = 2;
    if (max_k > 16) max_k = 16;

    string all((istreambuf_iterator<char>(cin)), istreambuf_iterator<char>());
    size_t nl = all.find('\n');
    string cipher_line = nl == string::npos ? all : all.substr(0, nl);
    string hint = nl == string::npos ? "" : all.substr(nl + 1);
    // Strip whitespace from cipher line.
    string clean;
    for (unsigned char c : cipher_line) if (!is_space(c)) clean.push_back((char)c);

    string raw;
    // Prefer hex when the token is strictly hex, otherwise base64.
    bool all_hex = clean.size() >= 32 && clean.size() % 2 == 0;
    for (unsigned char c : clean) {
        bool h = (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f') || (c >= 'A' && c <= 'F');
        if (!h) { all_hex = false; break; }
    }
    if (all_hex) {
        if (!decode_hex(clean, raw)) raw.clear();
    }
    if (raw.empty()) {
        if (!decode_base64(clean, raw)) raw = clean;
    }

    string result;
    if (hill_crack(raw, hint, max_k, 20.0, result)) {
        cout << "OK\n" << result;
        return 0;
    }
    cout << "ERR\nno crib produced valid UTF-8 plaintext (cipher bytes=" << raw.size() << ")";
    return 2;
}