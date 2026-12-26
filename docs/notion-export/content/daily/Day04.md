<table-of-contents />


[Day03](Day03.md) · [逐日目录](README.md) · [Day05](Day05.md)

## A. 当天工程目标

**原计划主线：** 实现 prependable/readable/writable Buffer、length-prefix 编解码、最大包长与非法包关闭

**原计划硬验收：** 1B 到上限边界测试；10000 次随机分片；超长/负长度/半包均可判定

计划勾选不等于实现或验收证据。本页以当前工作树为事实，教学扩展均单独标明。

## B. 前置知识

TCP无消息边界，一次read可以半帧或多帧。Buffer三段为prependable/readable/writable，满足readIndex≤writeIndex≤storage.size；消费移动索引，增长前可compact。span/string_view不延长寿命，异步业务必须取得owning copy。

## C. 需求拆解

1. 实现Buffer append/prepend/retrieve，过大消费失败且索引不变，增长先校验上限与溢出。
2. 定wire：magic4+length4+type2+requestId4+version1；body length为7至4MiB，总长8+length。
3. feed先凑magic再凑8字节prefix，验长后才累积metadata/payload；部分头只等待。
4. 完整帧同步callback，继续则消费并处理下一帧；stop/invalid终结本解码器。
5. m_feeding用RAII解除，callback重入抛logic_error，异常把状态置Invalid，禁止接着解析半可信状态。

## D. 核心实现原理

先append整批输入再验头，会让攻击者在拒绝之前逼出大分配。当前按target只复制到magic/prefix/header/full frame，边验证边累计，多帧批量输入复用单帧有界缓存。

线上length是uint32，“负数”编码会变超大值而被拒。memcpy再ntohl避免未对齐解引用/别名问题。length不含magic与length本身，不是常见的“4+payload”简化协议。

shared Buffer是存储机制，gateway PacketBuffer是容量策略；后者max1MiB，shared协议body max4MiB。要沿入口判断有效限制。分隔符协议易读但二进制需转义，定长协议简化组帧但浪费空间。

### 用一条具体输入推导解析状态

假设payload为3字节，则length=7+3=10、总帧长18。第一次feed只给3字节：pending=3，连magic都未凑齐，不能读length；第二次给5字节：先凑magic确认，再凑8字节prefix，此时length10合法，仍缺metadata；第三次给9字节：只复制到15字节header，再复制到17字节body，仍NeedMore；第四次给最后1字节并粘下一帧，先回调第一帧、retrieve至空，再从下一帧magic继续。回调次数只由完整帧决定，与feed次数无关。

<table header-row="true">
	<tr>
		<td>当前可读字节</td>
		<td>可做的校验</td>
		<td>下一目标</td>
	</tr>
	<tr>
		<td>0–3</td>
		<td>不读长度</td>
		<td>4字节magic</td>
	</tr>
	<tr>
		<td>4–7</td>
		<td>magic是否合法</td>
		<td>8字节prefix</td>
	</tr>
	<tr>
		<td>8–14</td>
		<td>body长度区间/最大值</td>
		<td>15字节header</td>
	</tr>
	<tr>
		<td>≥15且不足总长</td>
		<td>解码type/requestId并校验type/version，payload未齐</td>
		<td>8+bodyLength</td>
	</tr>
	<tr>
		<td>恰好总长</td>
		<td>交付借用帧、consume</td>
		<td>下一帧magic</td>
	</tr>
</table>

Buffer compact保留prependReserve，不能把m_readIndex前所有字节都当可复用；可复用前区是max(0,readIndex-prependReserve)。扩容按compact后readable计算required，避免被旧writeIndex误放大。空Buffer retrieve后索引恢复预留区；全读完后不恢复会让后续prepend头失去空间。

FrameProtocol将PacketDecision::Drop解释为消耗当前合法帧并继续，Close则关闭channel并停止codec回调；结构Invalid再计InvalidFrame。callback抛异常会被FrameProtocol捕获、计CallbackFailure并close，不会尝试继续这条字节流。这里的关闭不是每个错误都发送protobuf error：头本身不可信时直接断连是当前明确策略。

## E. 对照当前真实源码

链路：Host::received → ArenaProtocol::receive → FrameProtocol流状态 → PacketCodec::feed → PacketHeaderCodec::decodeFrames → FrameContext → policies/EnvelopeCodec。帧回调在owner同步执行；异步请求持有数据的责任在协议/dispatcher，Codec不应认识登录/Router。

实际源码节选：`shared/src/protocol/PacketCodec.cpp`，第 44 行起。

```c++
    if (m_feeding)
    {
        throw std::logic_error("reentrant PacketCodec::feed");
    }
    if (m_status != FrameDecodeStatus::NeedMore)
    {
        return m_status;
    }
    m_feeding = true;
    struct Guard
    {
        bool& flag;
        ~Guard()
        {
            flag = false;
```

实际源码节选：`shared/src/protocol/PacketCodec.cpp`，第 91 行起。

```c++
                    const auto bodyLength = ::ntohl(networkLength);
                    if (bodyLength > m_maxBodySize)
                    {
                        return m_status = FrameDecodeStatus::Invalid;
                    }
                    target = size < PacketHeader::kHeaderSize
                                 ? PacketHeader::kHeaderSize
                                 : PacketHeader::kPrefixSize +
                                       bodyLength;
                }
                if (size == target &&
                    status == HeaderDecodeStatus::Complete)
                {
```

## F. 验收与测试

在 WSL/Linux 的仓库根目录运行，先完成 cmake --preset gcc15 与 cmake --build --preset gcc15。

```bash
ctest --test-dir build --output-on-failure -R "PacketCodec|PacketHeaderCodec|PacketBuffer|FrameProtocol"
```

测试0/1/3/4/7/8/14/15字节分片、每个切点、多帧粘连、length<7/超限、magic/version错误、callback停止/异常/重入。固定seed跑10000次分片比较帧序列，同时记录peak pending。

**本页没有独立执行以上命令，也未执行本日长时负载/外部依赖演练。** 本轮统一运行结果见 [测试与故障排查](../11-测试性能与故障排查.md)；未归档量化证据的门槛仍待验收。

## G. 当天掌握程度自测

1. 收到7字节能否读length？
2. 先append再验长有何风险？
3. 把payload span存线程池会怎样？
4. 异常后为何不自动搜索下一个magic恢复？

## H. 不依赖 AI 的实践任务

独立写任意切片等价测试：编码20个不同type/id/payload帧，固定seed切成1至37字节feed。验收输出完全相同，加入callback stop与重入反例；不要照实现分支复制测试答案。

## I. 实现状态

- **已实现且有证据：** 三段Buffer、有界增量组帧、magic/version/length验证和重入保护。
- **已被重构替换：** 单纯length-prefix表述已扩展为15字节协议。
- **待验收：** 本轮统一套件通过10000帧随机切块与PacketCodec边界测试；不能将10000帧说成10000个独立随机实验。

**本轮已执行的共享证据：** PacketHeaderCodecTest.TenThousandFramesAcrossRandomChunks，均在 [CTest控制台（本地原始文件）](../../../developer-guide/evidence/事实索引.md) 标记Passed；准确运行范围与两项fd耗尽例外见 [验证记录](../evidence/验证记录.md)。这不改变“本页未单独重跑命令”的说明。

### 原计划阅读与个人训练边界

原理阅读：[tcp(7)](https://man7.org/linux/man-pages/man7/tcp.7.html)：流无消息边界；阅读 readv/writev 语义

成熟源码阅读：[muduo Buffer.cc](https://github.com/chenshuo/muduo/blob/master/muduo/net/Buffer.cc)：画三段不变量，解释双 iovec 的收益

这些是计划指定的后续阅读材料，本页不声称已分析对应外部版本。知识卡、周期复习、LeetCode、周赛和个人复盘无法由仓库证明，需读者独立完成。工程学习产出应至少包含自测口述、独立练习、一个失败样本与回归证据。

专题衔接：[协议编解码](../06-协议编解码与消息分发.md)。
