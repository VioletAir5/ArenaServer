from pathlib import Path
import hashlib,json,subprocess
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness')
out=root/'.cache/day35-observability/co-running-index'
out.mkdir(parents=True,exist_ok=True)
co=root/'services/lobby/src/RoomCoordinator.cpp'
test=root/'tests/lobby/RoomCoordinatorTest.cpp'
for p in [co,test]:
    original=out/'original'/p.relative_to(root)
    original.parent.mkdir(parents=True,exist_ok=True)
    assert not original.exists()
    original.write_bytes(p.read_bytes())
header=r'''/** @file
 * @brief Indexes owner-thread Room jobs through their physical completion.
 */
#pragma once
#include <cstddef>
#include <cstdint>
#include <map>
#include <optional>
#include <set>
#include <string>
#include <type_traits>
#include <utility>
#include "lobby/RoomDirectory.h"

namespace service::lobby::detail
{
enum class RoomJobLane { Data, Control };
/** @brief Identifies one exact data generation or control operation. */
struct RoomJobKey
{
    RoomIdentity room;
    std::string owner;
    std::uint64_t epoch{0};
    RoomJobLane lane{RoomJobLane::Control};
    auto operator<=>(const RoomJobKey&) const = default;
};
/** @brief Keeps token ownership and lane qualification in one owner value.
 *
 * Map nodes keep key pointers stable. Secondary entries are erased before
 * their map node can move or die. No public transport, hint or admin loan is
 * counted here; stop still waits for actual token completions.
 */
class RoomJobIndex final
{
public:
    using Token=std::uint64_t;
    using Key=RoomJobKey;
    using Lane=RoomJobLane;

    /** @brief Tests Data full-key or Control room uniqueness. */
    bool contains(const Key& key) const noexcept
    {
        return key.lane==Lane::Data ? data_.contains(key)
                                   : controls_.contains(key.room);
    }
    std::size_t size(Lane lane) const noexcept
    { return lane==Lane::Data ? data_.size() : controls_.size(); }
    std::size_t size() const noexcept { return jobs_.size(); }
    bool empty() const noexcept { return jobs_.empty(); }
    const Key* find(Token token) const noexcept
    {
        const auto found=jobs_.find(token);
        return found==jobs_.end()?nullptr:&found->second;
    }
    /** @brief Admits a token only after both indexes can retain it.
     * Allocation failure leaves neither a token nor a secondary entry.
     */
    bool insert(Token token,Key key)
    {
        if(!token) return false;
        auto [found,inserted]=jobs_.emplace(token,std::move(key));
        if(!inserted) return false;
        try
        {
            const auto& saved=found->second;
            const bool indexed=saved.lane==Lane::Data
                ?data_.insert(&saved).second
                :controls_.insert(saved.room).second;
            if(indexed) return true;
        }
        catch(...)
        {
            jobs_.erase(found);
            throw;
        }
        jobs_.erase(found);
        return false;
    }
    /** @brief Returns only the exact token/room loan, without allocating.
     * A late completion cannot remove a replacement epoch or another lane.
     */
    std::optional<Key> release(Token token,RoomIdentity room) noexcept
    {
        const auto found=jobs_.find(token);
        if(found==jobs_.end() || found->second.room!=room)
            return std::nullopt;
        const auto& key=found->second;
        if(key.lane==Lane::Data)
            data_.erase(&key);
        else
            controls_.erase(key.room);
        std::optional<Key> released(std::in_place,std::move(found->second));
        jobs_.erase(found);
        return released;
    }
private:
    struct DataLess
    {
        using is_transparent=void;
        bool operator()(const Key* a,const Key* b) const noexcept
        { return *a<*b; }
        bool operator()(const Key* a,const Key& b) const noexcept
        { return *a<b; }
        bool operator()(const Key& a,const Key* b) const noexcept
        { return a<*b; }
    };
    static_assert(std::is_nothrow_move_constructible_v<Key>);
    /// Owns every key until its exact physical job is returned.
    std::map<Token,Key> jobs_;
    /// Borrows stable map keys, including old and new Data generations.
    std::set<const Key*,DataLess> data_;
    /// Control serializes a room independently of Data generation.
    std::set<RoomIdentity> controls_;
};
} // namespace service::lobby::detail
'''
h=root/'services/lobby/src/RoomJobIndex.h'
assert not h.exists()
h.write_text(header)
s=co.read_text()
s=s.replace('#include "lobby/RoomCoordinator.h"','#include "lobby/RoomCoordinator.h"\n\n#include "RoomJobIndex.h"',1)
old='''    enum class Lane
    {
        Data,
        Control
    };
    struct JobKey
    {
        RoomIdentity room;
        std::string owner;
        std::uint64_t epoch{0};
        Lane lane{Lane::Control};
        auto operator<=>(const JobKey&) const = default;
    };
    using Token = std::uint64_t;'''
new='''    using Lane = detail::RoomJobLane;
    using JobKey = detail::RoomJobKey;
    using Token = detail::RoomJobIndex::Token;'''
assert s.count(old)==1
s=s.replace(old,new)
old='''        const auto found = running.find(currentJob);
        if (found == running.end() || found->second.room != id)
            return;
        const auto key = found->second;
        running.erase(found);
        if (!success)
        {
            retry[key] = Mono::now() + config.probe;
            std::lock_guard lock(mutex);
            ++counts.rejected;
        }'''
new='''        auto key = running.release(currentJob, id);
        if (!key)
            return;
        if (!success)
        {
            try
            {
                retry.insert_or_assign(
                    std::move(*key), Mono::now() + config.probe
                );
            }
            catch (const std::bad_alloc&)
            {
                // Retry bookkeeping cannot retain a completed physical loan.
            }
            std::lock_guard lock(mutex);
            ++counts.rejected;
        }'''
assert s.count(old)==1
s=s.replace(old,new)
old='''        const auto found = running.find(currentJob);
        return found != running.end() &&
                       found->second.lane == Lane::Data
                   ? client
                   : controlClient;'''
new='''        const auto* found = running.find(currentJob);
        return found && found->lane == Lane::Data ? client
                                                : controlClient;'''
assert s.count(old)==1
s=s.replace(old,new)
old='''        std::size_t count = 0;
        for (const auto& [token, job] : running)
        {
            if (job.lane == lane)
                ++count;
            if (job == key || (lane == Lane::Control &&
                               job.lane == lane && job.room == id))
                return false;
        }
        if (count >= (lane == Lane::Data ? 2 * config.maxInflight
                                         : config.maxInflight))
            return false;'''
new='''        if (running.contains(key))
            return false;
        if (running.size(lane) >=
            (lane == Lane::Data ? 2 * config.maxInflight
                                : config.maxInflight))
            return false;'''
assert s.count(old)==1
s=s.replace(old,new)
old='''        retry.erase(key);
        currentJob = ++nextToken;
        running.emplace(currentJob, std::move(key));
        return true;'''
new='''        const auto token = nextToken + 1;
        if (!running.insert(token, std::move(key)))
            return false;
        // All allocation has succeeded before qualification is consumed.
        retry.erase(*running.find(token));
        currentJob = nextToken = token;
        return true;'''
assert s.count(old)==1
s=s.replace(old,new)
s=s.replace('    std::map<Token, JobKey> running;','    detail::RoomJobIndex running;',1)
co.write_text(s)
tests=r'''
TEST(RoomJobIndex, ExactTokensKeepLaneAndGenerationOwnershipIndependent)
{
    using Index=service::lobby::detail::RoomJobIndex;
    using Lane=Index::Lane;
    using Key=Index::Key;
    Index jobs;
    const RoomIdentity room{7,3},other{8,4};
    const Key old{room,"worker:old",1,Lane::Data};
    const Key next{room,"worker:new",2,Lane::Data};
    const Key control{room,"worker:old",1,Lane::Control};
    EXPECT_FALSE(jobs.insert(0,old));
    ASSERT_TRUE(jobs.insert(1,old));
    EXPECT_FALSE(jobs.insert(2,old));
    ASSERT_TRUE(jobs.insert(2,next));
    ASSERT_TRUE(jobs.insert(3,control));
    EXPECT_FALSE(jobs.insert(4,{room,"worker:new",2,Lane::Control}));
    EXPECT_EQ(jobs.size(Lane::Data),2U);
    EXPECT_EQ(jobs.size(Lane::Control),1U);
    EXPECT_FALSE(jobs.release(1,other));
    ASSERT_TRUE(jobs.release(1,room));
    EXPECT_FALSE(jobs.release(1,room));
    EXPECT_FALSE(jobs.contains(old));
    EXPECT_TRUE(jobs.contains(next));
    EXPECT_TRUE(jobs.contains(control));
    ASSERT_NE(jobs.find(2),nullptr);
    EXPECT_EQ(*jobs.find(2),next);
    ASSERT_TRUE(jobs.release(3,room));
    const Key replacement{room,"worker:new",2,Lane::Control};
    ASSERT_TRUE(jobs.insert(4,replacement));
    EXPECT_FALSE(jobs.release(3,room));
    EXPECT_TRUE(jobs.contains(replacement));
    ASSERT_TRUE(jobs.release(2,room));
    ASSERT_TRUE(jobs.release(4,room));
    EXPECT_TRUE(jobs.empty());
}
TEST(RoomJobIndex, AdmissionAndReleaseMatchTheLinearLifetimeModel)
{
    using Index=service::lobby::detail::RoomJobIndex;
    using Lane=Index::Lane;
    using Key=Index::Key;
    using Token=Index::Token;
    Index jobs;
    std::vector<std::pair<Token,Key>> model;
    Token token=0;
    for(std::size_t step=0;step<384;++step)
    {
        const RoomIdentity room{1+step%7,1+(step/7)%2};
        const auto lane=step%3?Lane::Data:Lane::Control;
        Key key{room,step%2?"worker:old":"worker:new",1+(step/3)%3,lane};
        const bool duplicate=std::any_of(model.begin(),model.end(),
            [&](const auto& entry)
            {
                return lane==Lane::Control?
                    entry.second.lane==lane && entry.second.room==room:
                    entry.second==key;
            });
        // The model uses the documented independent lane quotas, not indexes.
        const std::size_t cap=lane==Lane::Data?8:4;
        const auto inLane=std::count_if(model.begin(),model.end(),
            [&](const auto& entry){return entry.second.lane==lane;});
        const bool available=!duplicate &&
            static_cast<std::size_t>(inLane)<cap;
        const bool admitted=!jobs.contains(key) && jobs.size(lane)<cap &&
            jobs.insert(++token,key);
        EXPECT_EQ(admitted,available) << step;
        if(admitted) model.emplace_back(token,key);
        if(step%2==0 && !model.empty())
        {
            const auto at=(step/2)%model.size();
            const auto ended=model[at];
            ASSERT_TRUE(jobs.release(ended.first,ended.second.room));
            EXPECT_FALSE(jobs.release(ended.first,ended.second.room));
            model.erase(model.begin()+static_cast<std::ptrdiff_t>(at));
        }
        EXPECT_EQ(jobs.size(),model.size());
        for(const auto expectedLane:{Lane::Data,Lane::Control})
            EXPECT_EQ(jobs.size(expectedLane),
                static_cast<std::size_t>(std::count_if(model.begin(),model.end(),
                    [&](const auto& entry){return entry.second.lane==expectedLane;})));
        for(const auto& entry:model)
        {
            ASSERT_NE(jobs.find(entry.first),nullptr);
            EXPECT_EQ(*jobs.find(entry.first),entry.second);
            EXPECT_TRUE(jobs.contains(entry.second));
        }
    }
    for(const auto& entry:model)
        EXPECT_TRUE(jobs.release(entry.first,entry.second.room));
    EXPECT_TRUE(jobs.empty());
    EXPECT_EQ(jobs.size(Lane::Data),0U);
    EXPECT_EQ(jobs.size(Lane::Control),0U);
}
'''
s=test.read_text()
s=s.replace('#include "lobby/RoomCoordinator.h"','#include "lobby/RoomCoordinator.h"\n\n#include "../../services/lobby/src/RoomJobIndex.h"',1)
# Insert after fixture anonymous namespace closes, before first registered test.
first=s.index('TEST(RoomCoordinator, OrdinaryReplyRetainsTheQualifiedCutoffDomain)')
s=s[:first]+tests+'\n'+s[first:]
test.write_text(s)
for p in [h,co,test]:
    proc=subprocess.run(['/usr/bin/clang-format-14','--style=file:/home/wzt/ArenaServer/.clang-format',
        '--assume-filename='+str(p)],input=p.read_text(),text=True,capture_output=True,check=True)
    p.write_text(proc.stdout)
manifest={'status':'SOURCE WRITTEN; NOT BUILT/TESTED; Root owns build release and commit',
'base':'66a26858dd4a14df23fe5bf37a4d9c17e14be28a',
'files':{str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest() for p in [h,co,test]},
'new_tests':['RoomJobIndex.ExactTokensKeepLaneAndGenerationOwnershipIndependent','RoomJobIndex.AdmissionAndReleaseMatchTheLinearLifetimeModel'],
'original_tests':'All originalRoomCoordinator cases/assertions/timeouts unchanged; existing held old/new generation integration coverage preserved.',
'remaining_gap':'Existing post-eligible/pre-RPC allocation exception can retain a token; Root explicitly keeps out of this index-only slice. No ownershipguard added.',
'no_build_no_native':True}
(out/'source-manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
print(json.dumps(manifest,indent=2))
