```mermaid
stateDiagram-v2
    [*] --> Created

    Created --> Running: start()
    Created --> Stopped: start() failed
    Created --> Stopped: shutdown()

    Running --> Running: start() / throw
    Running --> Stopped: shutdown()

    Stopped --> Stopped: start() / throw
    Stopped --> Stopped: shutdown()

    Stopped --> [*]
```
状态机如上