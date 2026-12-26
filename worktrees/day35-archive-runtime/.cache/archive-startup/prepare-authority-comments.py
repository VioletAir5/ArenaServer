from pathlib import Path
c=Path(__file__).resolve().parent;r=c.parents[1]
s=(r/'services/lobby/src/LobbyAuthority.cpp').read_text()
fields={'std::atomic<bool> ready{false};':'Release/acquire publication from the Store callback to the owner.','std::optional<Reader::ViewResult> viewResult;':'First-stage chain proof, consumed only after producer delivery ends.','std::optional<Reader::InspectResult> inspectResult;':'Structural ordered history tails, without evaluating room physics.','std::shared_ptr<const ReplayArchiveView> view;':'Private read capability matching exactly the startup head set.','std::shared_ptr<Reader> reader;':'Concrete consumer borrows the Store retained by immutable Config.','boost::asio::steady_timer wake;':'Prepared before admission; reused only after the callback returns.'}
for field,comment in fields.items():
 needle='        '+field;assert needle in s;s=s.replace(needle,'        /// '+comment+'\n'+needle)
methods={'void publishRecovered(':'Publishes a completely validated startup candidate on its owner.','void armRecovery(':'Prepares an owner notification or an independent delivery-tail poll.','void launchRecovery(':'Registers notification before admitting one concrete Reader stage.','void\n    advanceRecovery(':'Consumes one signaled stage after its real producer delivery drains.','void recoverArchives(':'Retains exact startup source and unexposed state across both reads.','bool recoveryDrained()':'Releases recovery only after its prepared wait and Store loans drain.'}
for method,comment in methods.items():
 needle='    '+method;assert needle in s;s=s.replace(needle,'    /** @brief '+comment+' */\n'+needle)
(c/'LobbyAuthority.documented.cpp').write_text(s)