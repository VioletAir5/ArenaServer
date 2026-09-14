#include<concurrent/ThreadPool.h>

namespace service
{

ThreadPool::ThreadPool(size_t threadCount, size_t queueSize)
    : _threadCount(threadCount),
    _tasks(queueSize)
{
    if (threadCount == 0)
    {
        throw std::invalid_argument("threadCount must be greater than 0");
    }

    _workers.reserve(threadCount);
}

ThreadPool::~ThreadPool()
{
    shutdown();
}

void ThreadPool::start()
{
    {
        std::lock_guard<std::mutex> lock(_stateMutex);
        if (_state != State::Created) 
        {
            throw std::runtime_error("can't restart threadpool");
        }
        _state = State::Starting;
    }

    // if occur error while creating thread, deal with rest thread and throw
    try 
    {
        for(size_t i = 0; i < _threadCount; i++)
        {   
            {
                std::lock_guard<std::mutex> lock(_stateMutex);
    
                if (_state == State::Stopping)
                    break;
                
                _workers.emplace_back([this] {
                    workerLoop();
                });
            }


        }
    }
    catch (...)
    {
        _tasks.close();
        for(auto& work: _workers)
        {
            if(work.joinable())
                work.join();
        }

        std::lock_guard<std::mutex> lock(_stateMutex);
        _state = State::Stopped;

        throw;
    }

    {
        std::lock_guard<std::mutex> lock(_stateMutex);
        if (_state == State::Starting)
        {
            _state = State::Running;
            return;
        }
    }

    // shutdown when starting
    _tasks.close();
    for(auto& work: _workers)
    {
        if(work.joinable())
            work.join();
    }

    std::lock_guard<std::mutex> lock(_stateMutex);
    _state = State::Stopped;
}

void ThreadPool::shutdown()
{
    {
        // deal with shutdown before init
        std::lock_guard<std::mutex> lock(_stateMutex);
        if (_state == State::Created) 
        {
            _state = State::Stopped;
            return;
        }

        // deal with shutdown while init
        if (_state == State::Starting)
        {
            _state = State::Stopping;
            return;
        }

        // deal with mutiple shutdown
        if (_state != State::Running)
        {
            return;
        }
        _state = State::Stopping;
    }
    _tasks.close();
    for (auto& worker : _workers)
    {
        if (worker.joinable())
            worker.join();
    }

    {
        std::lock_guard<std::mutex> lock(_stateMutex);
        _state = State::Stopped;
    }
}


void ThreadPool::workerLoop()
{
    onWorkerStart();

    std::optional<Task> task;

    while (task = _tasks.pop())
    {
        Task& current = *task;
        beforeExecute(current);

        current();

        afterExecute();
    }

    onWorkerStop();
}

} // namespace service
