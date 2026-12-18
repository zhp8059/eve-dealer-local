global using PersonalJobs=Dealer.PersonalSnapshot<Dealer.JobRow>;
using System.IO;

namespace Dealer;

internal sealed record JobRow(long job_id,long installer_id,int activity_id,long blueprint_id,int blueprint_type_id,
    long runs,string status,DateTimeOffset end_date):PersonalRow
{
    internal void Validate(long pilot)
    {
        if(job_id<=0 || installer_id!=pilot || activity_id<=0 || blueprint_id<=0 || blueprint_type_id<=0 ||
           runs<=0 || end_date==default || status is not ("active" or "paused" or "ready" or "delivered" or "cancelled" or "reverted"))
            throw new InvalidDataException("工业任务字段、归属或状态无效。");
    }

    string Activity=>activity_id switch{
        1=>"制造",3=>"时间效率研究",4=>"材料效率研究",5=>"复制",7=>"逆向工程",8=>"发明",9=>"反应",11=>"反应",
        _=>$"活动 #{activity_id}"
    };

    internal static string StatusName(string value)=>value switch{
        "active"=>"进行中","paused"=>"暂停","ready"=>"待交付","delivered"=>"已交付",
        "cancelled"=>"已取消","reverted"=>"已回退",_=>value
    };

    internal static bool Stale(long stamp,long now)=>stamp>now || now-stamp>=300;

    internal static List<IndustryJob> Display(PersonalJobs data,Item[] catalog)
    {
        var names=catalog.ToDictionary(x=>x.Id,x=>x.Name);
        return data.assets.OrderByDescending(j=>j.end_date).ThenByDescending(j=>j.job_id).Select(j=>
            new IndustryJob("char:"+data.character_id,j.job_id,j.installer_id,j.Activity,
                names.GetValueOrDefault(j.blueprint_type_id,$"类型 #{j.blueprint_type_id}"),
                j.runs,j.status,j.end_date.LocalDateTime.ToString("yyyy-MM-dd HH:mm:ss")){BlueprintId=j.blueprint_id}).ToList();
    }

    internal static Dictionary<(long,int),string> Occupied(PersonalJobs data)=>
        data.assets.Where(j=>j.status is "active" or "paused" or "ready")
            .GroupBy(j=>(j.blueprint_id,j.blueprint_type_id))
            .ToDictionary(g=>g.Key,g=>string.Join(" / ",g.Select(j=>$"{j.Activity} · {StatusName(j.status)}")));
}
