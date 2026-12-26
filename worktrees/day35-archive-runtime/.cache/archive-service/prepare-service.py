from pathlib import Path
import json,hashlib,subprocess,difflib
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-archive-runtime');cache=root/'.cache/archive-service';green=cache/'green';original=cache/'original';files=['services/lobby/include/lobby/LobbyService.h','services/lobby/src/LobbyService.cpp','services/lobby/app/main.cpp','tests/lobby/LobbyServiceTest.cpp','tests/lobby/ServiceStackFixture.py'];cache.mkdir(exist_ok=True)
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest();manifest={'base':subprocess.check_output(['git','rev-parse','HEAD'],cwd=root,text=True).strip(),'status':'CACHE ONLY; not applied/compiled/tested','files':{}}
for p in files:
 for tree in [green,original]:q=tree/p;q.parent.mkdir(parents=True,exist_ok=True);q.write_bytes((root/p).read_bytes())
 manifest['files'][p]={'source_sha256':sha(root/p)}
p=green/files[0];s=p.read_text().replace('#include <memory>','#include <memory>\n#include <optional>');s=s.replace('#include "lobby/RoomClient.h"','#include "lobby/RoomClient.h"\n#include "lobby/ReplayArchiver.h"')
s=s.replace('''    struct Config
    {''','''    struct ArchiveConfig
    {
        /// Private bounded file store, owned by this Service instance.
        ReplayArchiveStore::Config store;
        /// Fair bounded publication policy; Authority supplies its clock.
        ReplayArchiver::Config archiver;
    };
    struct Config
    {''',1)
s=s.replace('''        LobbyAuthority::Config authority;''','''        LobbyAuthority::Config authority;
        /// Absent preserves programmatic callers without an archive store.
        /// Service is the sole archive owner; do not inject authority.archiveStore.
        std::optional<ArchiveConfig> archive;''')
s=s.replace('''        LobbyAuthority::Stats authority;
''','''        LobbyAuthority::Stats authority;
        /// Controller retention and Store disk loans are distinct gauges.
        bool archiveEnabled{false};
        ReplayArchiver::Stats archiver;
        ReplayArchiveStore::Stats archive;
''');p.write_text(s)
p=green/files[1];s=p.read_text().replace('#include <atomic>','#include <atomic>\n#include <filesystem>')
s=s.replace('''    if (!config.maxJobs || config.maxJobs > 4096 ||''','''    if (config.authority.archiveStore || !config.maxJobs || config.maxJobs > 4096 ||''',1)
anchor='''std::expected<arena::lobby::MigrationReply, rpc::Status>
migrationView('''
helper='''/** @brief Constructs the unique archive before Authority queues recovery. */
std::shared_ptr<ReplayArchiveStore> openArchive(
    boost::asio::any_io_executor executor, LobbyService::Config& config
)
{
    if (!config.archive)
        return {};
    auto options = config.archive->store;
    if (options.directory.empty())
        options.directory = config.authority.journal.directory / "archives";
    // Store itself creates and validates its private 0700 leaf and lock.
    // Only the parent must exist before its openat-based constructor.
    std::filesystem::create_directories(
        std::filesystem::absolute(options.directory).parent_path()
    );
    auto store = std::make_shared<ReplayArchiveStore>(executor, std::move(options));
    config.authority.archiveStore = store;
    return store;
}
ReplayArchiver::Config archivePolicy(const LobbyService::Config& config)
{
    auto result = config.archive->archiver;
    result.now = config.authority.now;
    return result;
}

'''
assert s.count(anchor)==1;s=s.replace(anchor,helper+anchor,1)
s=s.replace('''        , authority(strand, config.authority)''','''        , archive(openArchive(strand, config))
        , authority(strand, config.authority)''',1)
s=s.replace('''        , timer(strand)
    {
    }
    ~State()''','''        , timer(strand)
    {
        if (archive)
            archiver = std::make_unique<ReplayArchiver>(
                strand, authority, archive, archivePolicy(config)
            );
    }
    ~State()''',1)
s=s.replace('''    void beginStop()
    {''','''    /** @brief Advances a monotonic drain barrier on the owner strand. */
    void drainArchive() noexcept
    {
        if (archiver)
            archiver->stop();
        // A physical manifest completion still borrows Authority.
        if (!archiver || archiver->stats().stopped)
            authority.stop();
        if (archive && authority.stats().stopped)
            archive->stop();
    }
    void beginStop()
    {''',1)
s=s.replace('''        coordinator.stop();
        authority.stop();
''','''        coordinator.stop();
        drainArchive();
''',1)
s=s.replace('''    LobbyAuthority authority;
    RoomCoordinator coordinator;
''','''    /// Constructed before Authority, destroyed after it; shared by all archive users.
    std::shared_ptr<ReplayArchiveStore> archive;
    LobbyAuthority authority;
    RoomCoordinator coordinator;
    /// Borrows the value member Authority until its physical pipeline stops.
    std::unique_ptr<ReplayArchiver> archiver;
''',1)
s=s.replace('''        if (stopping.load())
            beginStop();
        std::vector<std::shared_ptr<Job>> pending;''','''        if ((archiver && archiver->stats().failed) ||
            (archive && archive->stats().poisoned))
        {
            fatal = true;
            stopping = true;
        }
        if (stopping.load())
        {
            beginStop();
            drainArchive();
        }
        std::vector<std::shared_ptr<Job>> pending;''',1)
s=s.replace('''            coordinator.stats().stopped && authority.stats().stopped
''','''            coordinator.stats().stopped && authority.stats().stopped &&
            (!archiver || archiver->stats().stopped) &&
            (!archive || archive->stats().closed)
''',1)
s=s.replace('''        catch (...)
        {
            authority.stop();
        }
    }
    timer.expires_after(25ms);''','''        catch (...)
        {
            // Even exceptional stop keeps the same Authority/Store barrier.
            try { auth.stop(); } catch (...) {}
            try { storage.stop(); } catch (...) {}
            coordinator.stop();
            drainArchive();
        }
    }
    timer.expires_after(25ms);''',1)
s=s.replace('''    result.failed = result.authority.failed || m_state->fatal.load();''','''    result.archiveEnabled = bool(m_state->archive);
    if (m_state->archiver)
        result.archiver = m_state->archiver->stats();
    else
        result.archiver.stopped = true;
    if (m_state->archive)
        result.archive = m_state->archive->stats();
    else
    {
        result.archive.accepting = false;
        result.archive.writerStopped = result.archive.closed = true;
    }
    result.failed = result.authority.failed || m_state->fatal.load() ||
                    result.archiver.failed || result.archive.poisoned;''',1)
s=s.replace('''                    result.coordinatorPending;''','''                    result.coordinatorPending + result.archiver.pending +
                    result.archive.pending;''',1)
s=s.replace('''        result.ready = !result.stopping && result.authority.ready &&''','''        result.ready = !result.failed && !result.stopping && result.authority.ready &&''',1)
assert '            authority.stop();\n        }\n    }\n    timer.expires_after' not in s
p.write_text(s)
p=green/files[2];s=p.read_text();anchor='''    config.authority.bootId = bootIdentity();''';assert s.count(anchor)==1;s=s.replace(anchor,'''    config.archive.emplace();
    config.archive->store.directory = config.authority.journal.directory / "archives";
'''+anchor,1)
anchor='''        << ",\\"settlements_blocked\\":" << stats.settlementsBlocked
''';assert s.count(anchor)==1
s=s.replace(anchor,anchor+'''        << ",\\"archive_enabled\\":" << (stats.archiveEnabled ? "true" : "false")
        << ",\\"archive_controller_pending\\":" << stats.archiver.pending
        << ",\\"archive_controller_bytes\\":" << stats.archiver.pendingBytes
        << ",\\"archive_published_groups\\":" << stats.archiver.publishedGroups
        << ",\\"archive_store_pending\\":" << stats.archive.pending
        << ",\\"archive_store_bytes\\":" << stats.archive.pendingBytes
        << ",\\"archive_files\\":" << stats.archive.files
        << ",\\"archive_file_bytes\\":" << stats.archive.fileBytes
        << ",\\"archive_closed\\":" << (stats.archive.closed ? "true" : "false")
''',1);p.write_text(s)
p=green/files[4];s=p.read_text();anchor="""                        'Lobby retained actual operations or journal resources at shutdown')
""";assert s.count(anchor)==1
s=s.replace(anchor,anchor+"""                require(rows[-1].get('archive_enabled') is True and
                        rows[-1].get('archive_closed') is True and
                        all(rows[-1].get(key) == 0 for key in
                            ('archive_controller_pending', 'archive_controller_bytes',
                             'archive_store_pending', 'archive_store_bytes')),
                        'Lobby archive controller or Store physical work did not drain')
                require(all(isinstance(rows[-1].get(key), int) and rows[-1][key] >= 0
                            for key in ('archive_published_groups', 'archive_files',
                                        'archive_file_bytes')),
                        'Lobby archive accounting is missing or invalid')
                self.test.report.setdefault('lobby_archive_shutdowns', []).append({
                    key: rows[-1][key] for key in ('archive_enabled', 'archive_closed',
                        'archive_controller_pending', 'archive_controller_bytes',
                        'archive_store_pending', 'archive_store_bytes',
                        'archive_published_groups', 'archive_files', 'archive_file_bytes')})
""",1);p.write_text(s)
for p in files:
 if p.endswith(('.cpp','.h')):
  q=green/p;q.write_bytes(subprocess.run(['/usr/bin/clang-format-14','--style=file:/home/wzt/ArenaServer/.clang-format','--assume-filename='+str(root/p)],input=q.read_bytes(),capture_output=True,check=True).stdout)
 manifest['files'][p]['green_sha256']=sha(green/p)
(cache/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n');print(json.dumps({'status':manifest['status'],'base':manifest['base'],'cache_files':files,'actual_source_unchanged':all(sha(root/p)==v['source_sha256'] for p,v in manifest['files'].items())},indent=2))