#include "auth/JwtTokens.h"
#include <cassert>
#include <iostream>

int main()
{
    auto now = 1700000000LL;
    service::auth::JwtConfig configuration;
    configuration.key = std::string(32, 'k');
    configuration.now = [&] { return now; };
    service::auth::JwtTokens tokens(configuration);
    const auto issued = tokens.issue(arena::domain::PlayerId{7}, 3);
    assert(issued);
    assert(tokens.verify(issued->encoded));
    now -= 2;
    assert(!tokens.verify(issued->encoded));
    now += 2;
    assert(tokens.verify(issued->encoded));
    now = issued->claims.expiresAt;
    assert(!tokens.verify(issued->encoded));
    std::cout << "Authentic signer/verifier rejects after 2s rollback, accepts same signed token when UTC recovers, and rejects expiration\n";
}
