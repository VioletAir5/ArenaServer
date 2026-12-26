#include <boost/container/flat_map.hpp>
#include <algorithm>
#include <cassert>
#include <iostream>
#include <string>

struct Receipt
{
    bool applied;
    long expiresAt;
};

int main()
{
    boost::container::flat_map<std::string, Receipt> owned;
    for (int key = 0; key < 96; ++key)
        owned.emplace(std::to_string(key), Receipt{true, 9});
    const auto oldCapacity = owned.capacity();
    const auto rem = std::remove_if(owned.begin(), owned.end(),
        [](const auto& row) { return row.second.applied && row.second.expiresAt <= 10; });
    owned.erase(rem, owned.end());
    assert(owned.empty() && owned.capacity() == oldCapacity);
    std::cout << "retained after erase=" << owned.capacity();
    decltype(owned){}.swap(owned);
    assert(owned.empty() && owned.capacity() == 0);
    std::cout << " retained after swap=" << owned.capacity() << '\n';
}
