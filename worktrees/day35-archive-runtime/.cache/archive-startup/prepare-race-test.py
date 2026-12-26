from pathlib import Path
c=Path(__file__).resolve().parent;r=c.parents[1]
s=(r/'tests/lobby/LobbyAuthorityTest.cpp').read_text()
s=s.replace('    boost::asio::io_context context;', '''    boost::asio::io_context context;
    // Optional independent queues stay alive through fixture teardown.
    std::unique_ptr<boost::asio::io_context> storeCompletionIo,archiverIo;''',1)
s=s.replace('''            context.run_for(2ms);
            if (predicate())''','''            context.run_for(2ms);
            if(storeCompletionIo){storeCompletionIo->restart();storeCompletionIo->poll();}
            if(archiverIo){archiverIo->restart();archiverIo->poll();}
            if (predicate())''',1)
s=s.replace('''    archiveHistory();
    close();
    const auto sources = config.archiveViewLimits.maxSourceRecords;''','''    const Authority::Config defaults;
    EXPECT_EQ(defaults.archiveReplayLimits.maxTotalTicks,2000000);
    EXPECT_EQ(defaults.archiveReplayLimits.maxTotalBytes,256ULL*1024*1024);
    EXPECT_EQ(defaults.archiveReplayLimits.perFile.maxFileBytes,64ULL*1024*1024);
    archiveHistory();
    close();
    const auto sources = config.archiveViewLimits.maxSourceRecords;''',1)
s+='\n'+(c/'SparseDeferral.case.cpp').read_text()+'\n'+(c/'DuplicateReady.case.cpp').read_text()
(c/'LobbyAuthorityTest.16.candidate.cpp').write_text(s)