#include "persistence/AtomicJournal.h"
#include <boost/asio/io_context.hpp>
#include <cstdint>
#include <iostream>
#include <string_view>

int main(int count, char** args)
{
    if (count != 3)
        return 2;
    boost::asio::io_context io;
    using Store = arena::persistence::AtomicJournal;
    Store::Config config{args[1]};
    config.compressAppendRecords = std::string_view(args[2]) == "on";
    Store store(io.get_executor(), config);
    const auto state = store.snapshot();
    std::uint64_t digest = 14695981039346656037ULL;
    std::size_t bytes = 0;
    for (const auto& [key, value] : state->values)
    {
        for (const unsigned char byte : key)
            digest = (digest ^ byte) * 1099511628211ULL;
        digest = (digest ^ key.size()) * 1099511628211ULL;
        for (const unsigned char byte : value)
            digest = (digest ^ byte) * 1099511628211ULL;
        digest = (digest ^ value.size()) * 1099511628211ULL;
        bytes += key.size() + value.size();
    }
    std::cout << state->revision << ' ' << state->values.size() << ' '
              << bytes << ' ' << digest << '\n';
}
