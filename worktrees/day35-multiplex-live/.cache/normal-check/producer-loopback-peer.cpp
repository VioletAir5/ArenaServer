
#include <algorithm>
#include <array>
#include <cerrno>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <sys/socket.h>
#include <vector>

unsigned read32(const unsigned char* p)
{
    return (unsigned(p[0]) << 24) | (unsigned(p[1]) << 16) |
           (unsigned(p[2]) << 8) | unsigned(p[3]);
}
void put32(unsigned char* p, unsigned n)
{
    for (int i = 3; i >= 0; --i) { p[i] = n & 255; n >>= 8; }
}
bool sendAll(int fd, const std::vector<unsigned char>& bytes)
{
    std::size_t off = 0;
    while (off < bytes.size()) {
        const auto n = ::send(fd, bytes.data() + off, bytes.size() - off, MSG_NOSIGNAL);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) return false;
        off += n;
    }
    return true;
}
int main(int argc, char** argv)
{
    if (argc != 2) return 2;
    const int fd = std::atoi(argv[1]);
    const int yes = 1;
    const timeval timeout{3, 0};
    if (::setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &yes, sizeof(yes)) ||
        ::setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout)) ||
        ::setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &timeout, sizeof(timeout))) return 3;
    constexpr unsigned firstBatch = 4096;
    constexpr unsigned total = 6000000;
    constexpr unsigned char suffix[]{
        0x20,0x33,0x9a,0x03,0x2e,0x0a,0x2a,0x08,0x07,0x10,0x09,0x18,0x03,0x21,
        0x89,0x53,0x1d,0xbb,0xc7,0xfd,0x74,0xf4,0x2a,0x0c,0x08,0x0a,0x10,0x0b,
        0x18,0x0c,0x20,0x02,0x30,0x01,0x38,0x02,0x2a,0x06,0x08,0x14,0x10,0x15,
        0x18,0x16,0x30,0x01,0x38,0xd0,0x0f,0x10,0x01
    };
    std::array<unsigned char, 65536> input{};
    std::vector<unsigned char> output;
    output.reserve(firstBatch * 80);
    std::size_t live = 0;
    unsigned count = 0, sent = 0, firstResponseCount = 0;
    while (true) {
        const auto n = ::recv(fd, input.data() + live, input.size() - live, 0);
        if (n < 0 && errno == EINTR) continue;
        if (n < 0) { std::perror("loopback recv"); return 4; }
        if (!n) break;
        live += n;
        std::size_t off = 0;
        while (live - off >= 15) {
            const auto* p = input.data() + off;
            const auto body = read32(p + 4);
            if (read32(p) != 0x4152454e || body < 7 || body > 64 || p[9] != 1 ||
                p[14] != 1 || read32(p + 10) != count + 1 || count >= total) return 5;
            if (live - off < body + 8) break;
            off += body + 8;
            ++count;
            std::array<unsigned char, 80> reply{};
            put32(reply.data(), 0x4152454e);
            reply[9] = 2;
            put32(reply.data() + 10, count);
            reply[14] = 1;
            std::size_t len = 15;
            reply[len++] = 8;
            auto id = count;
            while (id > 127) { reply[len++] = (id & 127) | 128; id >>= 7; }
            reply[len++] = id;
            std::copy(std::begin(suffix), std::end(suffix), reply.begin() + len);
            len += sizeof(suffix);
            put32(reply.data() + 4, len - 8);
            output.insert(output.end(), reply.begin(), reply.begin() + len);
        }
        if (off) { live -= off; std::memmove(input.data(), input.data() + off, live); }
        if (!output.empty() && count >= firstBatch) {
            if (!firstResponseCount) firstResponseCount = count;
            if (!sendAll(fd, output)) break;
            sent = count;
            output.clear();
        }
    }
    std::printf("%u %u %u %zu\n", count, sent, firstResponseCount, live);
    return 0;
}
