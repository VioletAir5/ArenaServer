from pathlib import Path
p=Path(__file__).resolve().parents[2]
c=Path(__file__).resolve().parent
s=(p/'services/lobby/tools/ReplayExport.cpp').read_text()
s=s.replace('#include <chrono>', '#include <charconv>\n#include <chrono>\n#include <optional>\n#include <set>')
s=s.replace('#include "lobby/ReplayArchive.h"', '#include "lobby/ReplayArchiveView.h"')
s=s.replace('    std::unique_ptr<Store> store;', '''    std::unique_ptr<Store> store;
    std::unique_ptr<service::lobby::ReplayArchiveStore> archive;
    std::unique_ptr<service::lobby::ReplayArchiveViewReader> reader;''')
s=s.replace('''        if (!store)
            return true;
        store->stop();''', '''        if (reader) reader->stop();
        if (archive) archive->stop();
        if (store) store->stop();
        const auto closed = [&] {
            return (!reader || reader->stats().closed) &&
                   (!archive || archive->stats().closed) &&
                   (!store || store->stats().closed);
        };''')
s=s.replace('''        while (!store->stats().closed &&''', '''        while (!closed() &&''')
s=s.replace('''        return store->stats().closed;''', '''        return closed();''')
s=s.replace('journal worker exceeded shutdown polling budget', 'offline reader exceeded shutdown polling budget')
start=s.index('int run(int argc, char** argv)')
end=s.index('    std::error_code failure;',start)
s=s[:start]+'''struct Options
{
    /// No Store or directory is created solely to parse options.
    std::filesystem::path state, output, archive;
    Store::Config journal;
    service::lobby::ReplayArchiveStore::Config disk;
    service::lobby::ReplayArchiveViewReader::Limits view;
    service::lobby::ReplayArchiveReadLimits replay;
};
template<class T>
bool number(std::string_view value, T& output, std::uint64_t maximum)
{
    std::uint64_t parsed=0;
    const auto result=std::from_chars(value.data(),value.data()+value.size(),parsed);
    if(result.ec!=std::errc{} || result.ptr!=value.data()+value.size() ||
       !parsed || parsed>maximum) return false;
    output=static_cast<T>(parsed);
    return true;
}
bool arguments(int argc,char** argv,Options& o)
{
    std::set<std::string_view> seen;
    for(int i=1;i<argc;i+=2)
    {
        if(i+1==argc) return false;
        const std::string_view key(argv[i]),value(argv[i+1]);
        if(!seen.insert(key).second || value.empty()) return false;
        if(key=="--state-dir") o.state=value;
        else if(key=="--output-dir") o.output=value;
        else if(key=="--archive-dir") o.archive=value;
        else if(key=="--max-state-bytes")
        { if(!number(value,o.journal.maxStateBytes,256ULL*1024*1024)) return false; }
        else if(key=="--max-journal-bytes")
        { if(!number(value,o.journal.maxBytes,1024ULL*1024*1024)) return false; }
        else if(key=="--max-keys")
        { if(!number(value,o.journal.maxKeys,1000000)) return false; }
        else if(key=="--max-total-ticks")
        { if(!number(value,o.replay.maxTotalTicks,2000000)) return false; }
        else if(key=="--max-total-bytes")
        { if(!number(value,o.replay.maxTotalBytes,1024ULL*1024*1024)) return false; }
        else if(key=="--max-file-ticks")
        { if(!number(value,o.replay.perFile.maxTicks,2000000)) return false; }
        else if(key=="--max-file-bytes")
        { if(!number(value,o.replay.perFile.maxFileBytes,1024ULL*1024*1024)) return false; }
        else if(key=="--archive-max-bytes")
        { if(!number(value,o.disk.maxBytes,16ULL*1024*1024*1024)) return false; }
        else if(key=="--archive-max-files")
        { if(!number(value,o.disk.maxFiles,65536)) return false; }
        else if(key=="--view-max-heads")
        { if(!number(value,o.view.maxHeads,65536)) return false; }
        else if(key=="--view-max-packs")
        { if(!number(value,o.view.maxPacks,65536)) return false; }
        else if(key=="--view-max-groups")
        { if(!number(value,o.view.maxGroups,4194304)) return false; }
        else if(key=="--view-max-records")
        { if(!number(value,o.view.maxSourceRecords,2000000)) return false; }
        else if(key=="--view-max-source-bytes")
        { if(!number(value,o.view.maxSourceBytes,16ULL*1024*1024*1024)) return false; }
        else if(key=="--view-max-metadata-bytes")
        { if(!number(value,o.view.maxMetadataBytes,256ULL*1024*1024)) return false; }
        else return false;
    }
    o.replay.maxSnapshotKeys=o.journal.maxKeys;
    return !o.state.empty() && !o.output.empty();
}
/** @brief Waits for a finite offline operation while its real physical
 * Store loan and callback remain owned by Runtime. */
template<class T,class Start>
std::optional<T> wait(Runtime& runtime,Start&& start)
{
    auto result=std::make_shared<std::optional<T>>();
    if(!start([result](T value){result->emplace(std::move(value));}))
        return std::nullopt;
    const auto end=std::chrono::steady_clock::now()+60s;
    while(!*result && std::chrono::steady_clock::now()<end)
    {
        runtime.context.restart();
        runtime.context.run_for(5ms);
        std::this_thread::yield();
    }
    if(!*result) return std::nullopt;
    return std::move(**result);
}
int run(int argc, char** argv)
{
    Runtime runtime;
    Options options;
    if(!arguments(argc,argv,options))
        return error(runtime,"invalid","invalid or repeated replay export option; --state-dir and --output-dir are required");
    const auto& state=options.state;
    const auto& output=options.output;
''' +s[end:]
s=s.replace('''        Store::Config config;
        config.directory = state;''', '''        auto config=options.journal;
        config.directory = state;''')
a=s.index('    auto archives = service::lobby::assembleReplayArchives(*snapshot);')
b=s.index('    if (!archives)',a)
s=s[:a]+'''    using namespace service::lobby;
    std::expected<std::vector<ReplayArchive>, ReplayArchiveError> archives;
    const std::string prefix="room-directory/archive/";
    const auto first=snapshot->values.lower_bound(prefix);
    const bool heads=first!=snapshot->values.end() && first->first.starts_with(prefix);
    if(heads)
    {
        const auto archiveStatus=std::filesystem::symlink_status(options.archive,failure);
        if(options.archive.empty() || failure || !std::filesystem::is_directory(archiveStatus))
            return error(runtime,"invalid","canonical archive heads require --archive-dir naming an existing nonsymlink directory");
        try
        {
            auto config=options.disk;
            config.directory=options.archive;
            runtime.archive=std::make_unique<ReplayArchiveStore>(runtime.context.get_executor(),config);
            runtime.reader=std::make_unique<ReplayArchiveViewReader>(*runtime.archive,options.view);
        }
        catch(...)
        { return error(runtime,"unavailable","cannot lock and validate the archive directory"); }
        auto view=wait<ReplayArchiveViewReader::ViewResult>(runtime,[&](auto completion){
            return runtime.reader->validate(*snapshot,std::move(completion));
        });
        if(!view) return error(runtime,"unavailable","archive validation was rejected or did not complete");
        if(!*view) archives=std::unexpected(std::move(view->error()));
        else
        {
            auto result=wait<ReplayArchiveViewReader::AssembleResult>(runtime,[&](auto completion){
                return runtime.reader->assemble(snapshot,**view,options.replay,std::move(completion));
            });
            if(!result) return error(runtime,"unavailable","archive replay was rejected or did not complete");
            archives=std::move(*result);
        }
    }
    else archives=assembleReplayArchivesWithLimits(*snapshot,options.replay);
''' +s[b:]
s=s.replace('''            partial,
            archive.log
''','''            partial,
            archive.log,
            options.replay.perFile
''')
s=s.replace('''              << snapshot->revision << "\\\",\\\"files\\\":[";''','''              << snapshot->revision << "\\\",\\\"max_total_ticks\\\":\\\""
              << options.replay.maxTotalTicks << "\\\",\\\"max_total_bytes\\\":\\\""
              << options.replay.maxTotalBytes << "\\\",\\\"max_file_bytes\\\":\\\""
              << options.replay.perFile.maxFileBytes << "\\\",\\\"files\\\":[";''')
(c/'ReplayExport.candidate.cpp').write_text(s)