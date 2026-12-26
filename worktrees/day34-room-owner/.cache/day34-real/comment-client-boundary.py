from pathlib import Path
p=Path('services/lobby/include/lobby/RoomClient.h');s=p.read_text()
s=s.replace('''        std::shared_ptr<arena::runtime::ConfigStore> runtime;''','''        /// Immutable discovery source acquired for each admission, when configured.
        std::shared_ptr<arena::runtime::ConfigStore> runtime;''',1)
s=s.replace('''        std::size_t maxInflight{256};''','''        /// Bound on accepted transports, including queued completion delivery.
        std::size_t maxInflight{256};''',1)
s=s.replace('''        std::chrono::milliseconds timeout{1000};''','''        /// Per-call child budget clipped to the inherited parent deadline.
        std::chrono::milliseconds timeout{1000};''',1)
s=s.replace('''    RoomClient(boost::asio::any_io_executor, Config);''','''    /** @brief Validates route policy and constructs a bounded native client.
     * @param[in] executor Executor kept alive through all accepted completions.
     * @param[in] config Exact routes, role credential and finite transport bounds.
     */
    RoomClient(boost::asio::any_io_executor executor, Config config);''',1)
s=s.replace('''    ~RoomClient() noexcept;''','''    /** @brief Requests transport stop and erases the retained role credential. */
    ~RoomClient() noexcept;''',1)
comments={
'create':'Computes an initial image on the exact worker without creating a private cache record.',
'stage':'Validates and durably stages an inactive image with its exact transfer identity.',
'activate':'Installs the image already acknowledged by Lobby; it cannot publish canonical state.',
'execute':'Computes an isolated ordered-prefix proposal without advancing canonical authority.',
'freeze':'Fences the exact cached owner epoch while preserving newer staged transfers.',
'retire':'Releases the exact cached image while retaining its epoch fence.'}
for method,brief in comments.items():
 anchor='    Admission '+method+'('
 assert anchor in s;s=s.replace(anchor,'    /** @brief '+brief+' */\n'+anchor,1)
s=s.replace('''    void stop();''','''    /** @brief Fences admission and cancels transports without waiting for delivery. */
    void stop();''',1)
s=s.replace('''    std::size_t inflight() const;''','''    /** @brief Counts real accepted transports until their completion dispatch ends. */
    std::size_t inflight() const;''',1)
s=s.replace('''    Result<boost::asio::ip::tcp::endpoint>
    endpoint''','''    /** @brief Resolves only the requested node and its required readiness policy. */
    Result<boost::asio::ip::tcp::endpoint>
    endpoint''',1)
s=s.replace('''    Admission exchange(''','''    /** @brief Captures a route and installs role-bound inherited RPC metadata. */
    Admission exchange(''',1)
s=s.replace('''    template <class Request, class Reply, class Verify>
    Admission typed(''','''    /** @brief Encodes one request and verifies the complete typed reply identity. */
    template <class Request, class Reply, class Verify>
    Admission typed(''',1)
s=s.replace('''    Admission hint(''','''    /** @brief Shares exact cache-receipt validation for freeze and retirement. */
    Admission hint(''',1)
s=s.replace('''    Config m_config;
    arena::internal_rpc::Client m_client;''','''    /// Immutable routes and role policy; the credential is erased at destruction.
    Config m_config;
    /// Physical socket, cancellation, deadline and admission owner.
    arena::internal_rpc::Client m_client;''',1);p.write_text(s)
p=Path('services/room/worker/include/room/RoomWorker.h');s=p.read_text();old='''    RoomWorker(boost::asio::any_io_executor, Config);''';assert old in s;s=s.replace(old,'''    /** @brief Validates and recovers the private cache before publishing readiness.
     * @param[in] executor Executor pumped until the worker reports stopped.
     * @param[in] config Node identity, private journal and bounded RPC policy.
     */
    RoomWorker(boost::asio::any_io_executor executor, Config config);''',1);p.write_text(s)