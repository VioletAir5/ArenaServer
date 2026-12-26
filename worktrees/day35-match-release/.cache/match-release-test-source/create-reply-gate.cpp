/** @brief Transparently forwards actual Worker frames while retaining
 * the first successful Create reply before Authority submission. */
class CreateReplyGate
{
    using Tcp = boost::asio::ip::tcp;
    struct Peer : std::enable_shared_from_this<Peer>
    {
        CreateReplyGate& owner;
        Tcp::socket front, back;
        std::array<unsigned char, 4> header{};
        std::string request, response, method;
        bool closed{false};
        explicit Peer(CreateReplyGate& value)
            : owner(value)
            , front(value.io)
            , back(value.io)
        {
        }
        std::uint32_t length() const
        {
            return (std::uint32_t(header[0]) << 24) |
                   (std::uint32_t(header[1]) << 16) |
                   (std::uint32_t(header[2]) << 8) | header[3];
        }
        void close()
        {
            if (std::exchange(closed, true))
                return;
            boost::system::error_code ignored;
            front.close(ignored);
            back.close(ignored);
            owner.peers.erase(shared_from_this());
        }
        void readRequest()
        {
            const auto self = shared_from_this();
            boost::asio::async_read(
                front,
                boost::asio::buffer(header),
                [self](auto error, auto)
                {
                    const auto size = self->length();
                    if (error || !size ||
                        size > arena::internal_rpc::Client::maxFrame)
                        return self->close();
                    self->request.resize(size);
                    boost::asio::async_read(
                        self->front,
                        boost::asio::buffer(self->request),
                        [self](auto error, auto)
                        {
                            arena::rpc::Request parsed;
                            if (error ||
                                !parsed.ParseFromString(self->request
                                ))
                                return self->close();
                            self->method = parsed.method();
                            self->back.async_connect(
                                self->owner.target,
                                [self](auto error)
                                {
                                    if (error)
                                        return self->close();
                                    self->request.insert(
                                        0,
                                        reinterpret_cast<const char*>(
                                            self->header.data()
                                        ),
                                        4
                                    );
                                    boost::asio::async_write(
                                        self->back,
                                        boost::asio::buffer(
                                            self->request
                                        ),
                                        [self](auto error, auto)
                                        {
                                            if (error)
                                                return self->close();
                                            self->readResponse();
                                        }
                                    );
                                }
                            );
                        }
                    );
                }
            );
        }
        void readResponse()
        {
            const auto self = shared_from_this();
            boost::asio::async_read(
                back,
                boost::asio::buffer(header),
                [self](auto error, auto)
                {
                    const auto size = self->length();
                    if (error || !size ||
                        size > arena::internal_rpc::Client::maxFrame)
                        return self->close();
                    self->response.resize(size);
                    boost::asio::async_read(
                        self->back,
                        boost::asio::buffer(self->response),
                        [self](auto error, auto)
                        {
                            if (error)
                                return self->close();
                            arena::rpc::Response parsed;
                            if (self->owner.hold &&
                                self->method == "room.create" &&
                                parsed.ParseFromString(self->response
                                ) &&
                                parsed.status() == rpc::OK)
                            {
                                if (self->owner.held)
                                {
                                    ADD_FAILURE()
                                        << "unexpected second Create";
                                    return self->close();
                                }
                                self->owner.held = self;
                                return;
                            }
                            self->send();
                        }
                    );
                }
            );
        }
        void send()
        {
            const auto self = shared_from_this();
            response.insert(
                0,
                reinterpret_cast<const char*>(header.data()),
                4
            );
            boost::asio::async_write(
                front,
                boost::asio::buffer(response),
                [self](auto, auto) { self->close(); }
            );
        }
    };
    boost::asio::io_context& io;
    Tcp::acceptor acceptor;
    Tcp::endpoint target;
    std::set<std::shared_ptr<Peer>> peers;
    std::shared_ptr<Peer> held;
    bool hold{true};
    void accept()
    {
        const auto peer = std::make_shared<Peer>(*this);
        acceptor.async_accept(
            peer->front,
            [this, peer](auto error)
            {
                if (!error)
                {
                    peers.insert(peer);
                    peer->readRequest();
                    accept();
                }
            }
        );
    }

public:
    CreateReplyGate(
        boost::asio::io_context& context, std::uint16_t port
    )
        : io(context)
        , acceptor(
              context, {boost::asio::ip::address_v4::loopback(), 0}
          )
        , target(boost::asio::ip::address_v4::loopback(), port)
    {
        accept();
    }
    std::uint16_t port() const
    {
        return acceptor.local_endpoint().port();
    }
    bool waiting() const
    {
        return bool(held);
    }
    arena::room::CreateReply reply() const
    {
        arena::rpc::Response envelope;
        arena::room::CreateReply result;
        if (!held || !envelope.ParseFromString(held->response) ||
            envelope.status() != rpc::OK ||
            !result.ParseFromString(envelope.payload()))
            throw std::runtime_error(
                "missing actual Worker Create reply"
            );
        return result;
    }
    void release()
    {
        hold = false;
        if (const auto peer = std::exchange(held, {}))
            peer->send();
    }
    ~CreateReplyGate()
    {
        boost::system::error_code ignored;
        acceptor.close(ignored);
        held.reset();
        while (!peers.empty())
            (*peers.begin())->close();
    }
};
