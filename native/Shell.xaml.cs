using System.IO;
using System.Globalization;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Data;
using System.Windows.Input;
using Microsoft.Win32;

namespace Dealer;

public partial class Shell : Window
{
    static readonly Dictionary<string,int> Hubs = new() {
        ["吉他"]=10000002, ["艾玛"]=10000043, ["多迪谢"]=10000032, ["伦斯"]=10000030, ["赫克"]=10000042
    };
    Item[] localItems = [];
    Item[] items = [];
    List<Deal> deals = [];
    string? path;
    string? legacyFile;
    internal string? ChooseLegacy()
    {
        if(legacyFile!=null && File.Exists(legacyFile))return legacyFile;
        var dialog=new OpenFileDialog{Title="选择原版 industry.db（本次运行只读共用）",Filter="SQLite|*.db;*.sqlite;*.sqlite3"};
        return dialog.ShowDialog(this)==true?dialog.FileName:null;
    }
    void RememberLegacy(string file)
    {
        legacyFile=file;
        DescribeSources();
    }
    void DescribeSources()
    {
        string marketSource=path==null?"未加载":path==Sync.Market?"公开缓存（历史按需获取）":"旧库";
        SourceLabel.Text=$"行情 · {marketSource}     只读业务库 · {legacyFile??"未选择"}";
    }
    internal void UsePublicCache()
    {
        items=localItems;
        path=File.Exists(Sync.Market)?Sync.Market:null;
        DescribeSources();
        InvalidateDeals();
    }
    bool market,listingMode;
    CancellationTokenSource? scan;
    int revision;

    [STAThread]
    static int Main(string[] args)
    {
        SQLitePCL.raw.SetProvider(new SQLitePCL.SQLite3Provider_winsqlite3());
        var app = new Application();
        if (args.FirstOrDefault() == "--self-test") return Checks.Run(args);
        var window = new Shell();
        
        window.Loaded += async (_,_) => {
            await window.LoadData(null);
            await window.StartSync();
        };
        return app.Run(window);
    }

    public Shell()
    {
        InitializeComponent();
        SizeChanged+=(_,_)=>{
            bool shortWindow=ActualHeight<630;
            Workspace.Margin=shortWindow?new Thickness(10,4,10,4):new Thickness(22,16,22,16);
            Options.Padding=shortWindow?new Thickness(6,2,6,2):new Thickness(14,10,14,10);
            Status.MaxHeight=SyncLabel.MaxHeight=shortWindow?21:40;
            NavScroll.MaxHeight=shortWindow?52:110;
            OptionsScroll.MaxHeight=shortWindow?76:175;
        };
        Origin.ItemsSource = Hubs.Keys.ToArray();
        Destination.ItemsSource = Hubs.Keys.ToArray();
        Origin.SelectedIndex = 0;
        Destination.SelectedIndex = 1;
        Origin.SelectionChanged += (_,_) => InvalidateDeals();
        Destination.SelectionChanged += (_,_) => InvalidateDeals();
        foreach (var field in new[]{Cash,Cargo,Tax,Slip,Freight,Broker,Days,Share,MinNet,MinRoi,MinDensity})
            field.TextChanged += (_,_) => InvalidateDeals();
        Strategy.SelectionChanged += (_,_) => InvalidateDeals();
        History.Click += (_,_) => InvalidateDeals();
        PreviewKeyDown += (_,e) => {
            if (e.Key == Key.F && Keyboard.Modifiers == ModifierKeys.Control)
            { Query.Focus(); Query.SelectAll(); e.Handled = true; }
        };
        Closed += (_,_) => {scan?.Cancel(); syncing?.Cancel();};
        ApplyTheme(false);
        Switch(Home,new());
    }

    CancellationTokenSource? syncing;
    static string SettingsFile => Path.Combine(Sync.Root,"route.txt");
    void SaveSettings(object? sender,RoutedEventArgs e)
    {
        try
        {
            Directory.CreateDirectory(Sync.Root);
            File.WriteAllLines(SettingsFile,[(string)Origin.SelectedItem,(string)Destination.SelectedItem,Auto.IsChecked.ToString()!]);
        }
        catch(Exception ex){SyncLabel.Text=ex.Message;}
    }
    async Task StartSync()
    {
        Refresh.IsEnabled=OpenButton.IsEnabled=Calculate.IsEnabled=false;
        try
        {
            if(File.Exists(SettingsFile) && File.ReadAllLines(SettingsFile) is [var a,var b,var enabled])
            {
                if(Hubs.ContainsKey(a)&&Hubs.ContainsKey(b)&&a!=b){Origin.SelectedItem=a;Destination.SelectedItem=b;}
                Auto.IsChecked=enabled=="True";
            }
            Origin.SelectionChanged+=SaveSettings;
            Destination.SelectionChanged+=SaveSettings;
            if(File.Exists(Sync.Market)) path=Sync.Market;
            if(File.Exists(Sync.StaticFile)) items=await Task.Run(()=>Sync.ReadStatic(Sync.StaticFile));
            else if(File.Exists(Sync.Catalog)) items=await Task.Run(()=>Data.ReadCatalog(File.OpenRead(Sync.Catalog)));
            DescribeSources();
            InvalidateDeals();
        }
        catch(Exception ex){SyncLabel.Text=ex.Message;}
        localItems=items;
        Refresh.IsEnabled=OpenButton.IsEnabled=Calculate.IsEnabled=true;
        if(Auto.IsChecked==true) await Synchronize(true);
    }
    async void RefreshClick(object sender,RoutedEventArgs e)=>await Synchronize(false);
    void AbortClick(object sender,RoutedEventArgs e)=>syncing?.Cancel();

    async void ImportSde(object sender,RoutedEventArgs e)
    {
        var dialog=new OpenFileDialog{Title="导入 EVE JSONL 静态数据",Filter="SDE JSONL|*.zip"};
        if(dialog.ShowDialog(this)==true)await Synchronize(false,dialog.FileName);
    }
    async Task Synchronize(bool auto,string? archive=null)
    {
        if(syncing!=null || scan!=null) return;
        string a=(string)Origin.SelectedItem,b=(string)Destination.SelectedItem;
        if(archive==null && a==b){SyncLabel.Text="请选择不同的贸易中心";return;}
        using var source=syncing=new();
        Abort.IsEnabled=true;
        OpenButton.IsEnabled=Calculate.IsEnabled=Refresh.IsEnabled=Origin.IsEnabled=Destination.IsEnabled=Swap.IsEnabled=false;
        Busy.Visibility=Visibility.Visible;
        List<string> errors=[];
        var service=new Sync(s=>Dispatcher.Invoke(()=>SyncLabel.Text=s),source.Token);
        try
        {
            Directory.CreateDirectory(Sync.Root);
            if(archive!=null)
            {
                localItems=await Task.Run(()=>service.Import(archive,Sync.StaticFile));
                legacyFile=null;
                SyncLabel.Text=$"已导入 {localItems.Length:N0} 个物品、工业配方和星门 · 可离线使用";
                return;
            }
            try
            {
                if(await Task.Run(service.UpdateTypes) is Item[] updated) localItems=updated;
            }
            catch(Exception ex) when(!source.IsCancellationRequested){errors.Add("SDE "+ex.Message);}
            source.Token.ThrowIfCancellationRequested();
            try{await Task.Run(service.UpdatePrices);}
            catch(Exception ex) when(!source.IsCancellationRequested){errors.Add("市场均价 "+ex.Message);}
            foreach(string name in new[]{a,b})
            {
                source.Token.ThrowIfCancellationRequested();
                try {await Task.Run(()=>service.Station(Hubs[name],name,auto));}
                catch(Exception ex) when(!source.IsCancellationRequested){errors.Add(name+" "+ex.Message);}
            }
            SyncLabel.Text=errors.Count==0?"同步完成   "+DateTime.Now.ToString("HH:mm"):string.Join(" · ",errors);
        }
        catch(OperationCanceledException){SyncLabel.Text="同步已取消，保留完整快照";}
        catch(Exception ex){SyncLabel.Text=ex.Message;}
        finally
        {
            if(archive!=null && legacyFile!=null) DescribeSources();
            else if(errors.Count==0 && !source.IsCancellationRequested) UsePublicCache();
            else if(path==null || path==Sync.Market) UsePublicCache();
            else SyncLabel.Text+=" · 保留旧库行情";
            syncing=null;
            Abort.IsEnabled=false;
            OpenButton.IsEnabled=Calculate.IsEnabled=Refresh.IsEnabled=Origin.IsEnabled=Destination.IsEnabled=Swap.IsEnabled=true;
            Busy.Visibility=Visibility.Collapsed;
        }
    }

    bool light;
    void ApplyTheme(bool useLight)
    {
        light=useLight;
        string[] dark=["0B1220","E5EDF7","101B2D","F2F7FF","152238","9CAFC5","56D6BE","F0B44C","142338"];
        string[] day=["EDF3FA","172E49","FFFFFF","112842","FFFFFF","445D79","006C5A","874800","F0F5FA"];
        for(int i=0;i<dark.Length;i++)
            Resources["B"+dark[i]]=new System.Windows.Media.BrushConverter().ConvertFromString("#"+(light?day[i]:dark[i]));
    }
    void Theme(object sender,RoutedEventArgs e)=>ApplyTheme(!light);
    void ResizeRows(object sender,RoutedEventArgs e)
    {
        Table.RowHeight=Table.RowHeight==38?30:38;
        Density.Content=Table.RowHeight==38?"紧凑行高":"标准行高";
    }

    void Switch(object sender, RoutedEventArgs e)
    {
        bool changeMode=sender==ListingPage&&!listingMode || sender==Market&&listingMode;
        if(changeMode)
        {
            listingMode=sender==ListingPage;
            InvalidateDeals();
        }
        market = sender == Market || sender==ListingPage;
        Strategy.Visibility=InstantHint.Visibility=listingMode?Visibility.Collapsed:Visibility.Visible;
        ListingOptions.Visibility=listingMode?Visibility.Visible:Visibility.Collapsed;
        Calculate.Content=listingMode?"估算挂单":"计算机会";
        Home.IsEnabled = sender != Home;
        Overview.Visibility = sender == Home ? Visibility.Visible : Visibility.Collapsed;
        Library.IsEnabled = sender != Library;
        Market.IsEnabled = sender!=Market;
        ListingPage.IsEnabled=sender!=ListingPage;
        Options.Visibility = market ? Visibility.Visible : Visibility.Collapsed;
        Table.Items.SortDescriptions.Clear();
        Table.ItemsSource = null;
        Table.FrozenColumnCount = 0;
        while (Table.Columns.Count > 1) Table.Columns.RemoveAt(1);
        void Col(string title, string prop, int width, string? format=null)
        {
            Table.Columns.Add(new DataGridTextColumn { Header=title, Width=width,
                Binding=new Binding(prop){ StringFormat=format }, SortMemberPath=prop });
        }
        Col("物品名称", market ? "Item.Name" : "Name", 240);
        Table.FrozenColumnCount = 2;
        if (market)
        {
            Col("净利润 ISK","Net",145,"N2"); Col("回报率","Roi",105,"P2");
            Col(listingMode?"估算数量":"可成交量","Qty",115,"N0"); Col("星域日均量","Daily",135,"N1"); Col("买入均价","Ask",140,"N2");
            if(listingMode)Col("估算天数","SellDays",110,"N2");
            Col(listingMode?"目标挂价":"卖出均价","Bid",140,"N2"); Col("总成本","Cost",145,"N2");
            Col("货舱 m³","Space",115,"N2"); Col("利润 / m³","Density",140,"N2");
            Col("提示","Note",150);
        }
        else
        {
            Col("类型 ID","Id",115); Col("英文名称","English",328);
            Col("所属分组","Group",220); Col("包装优先 m³","Size",160,"#,0.####");
        }
        UpdateRows();
    }

    void InvalidateDeals()
    {
        scan?.Cancel();
        deals = [];
        tradeStatus = path == null ? "请同步当前路线或打开已同步的旧库。" : "选择路线和参数后点击计算机会。";
        UpdateRows();
    }
    string tradeStatus = "";
    void RankDeals(object sender,RoutedEventArgs e)
    {
        using(Table.Items.DeferRefresh())
        {
            var sorts=Table.Items.SortDescriptions;
            sorts.Clear();
            if(((Button)sender).Tag is string key)
            {
                sorts.Add(new(key,System.ComponentModel.ListSortDirection.Descending));
                sorts.Add(new("Item.Id",System.ComponentModel.ListSortDirection.Ascending));
            }
        }
        UpdateRows();
        if(Table.Items.Count>0)Table.ScrollIntoView(Table.Items[0]);
    }

    void UpdateRows()
    {
        revision++;
        string q = Query.Text.Trim();
        var sorts = Table.Items.SortDescriptions.ToArray();
        if (market) Table.ItemsSource = q == "" ? deals : deals.Where(d=>d.Item.Matches(q)).ToList();
        else Table.ItemsSource = q == "" ? items : items.Where(i=>i.Matches(q)).ToArray();
        if (!Table.Items.SortDescriptions.SequenceEqual(sorts))
        {
            using var refresh=Table.Items.DeferRefresh();
            Table.Items.SortDescriptions.Clear();
            foreach (var sort in sorts) Table.Items.SortDescriptions.Add(sort);
        }
        foreach (var col in Table.Columns)
            col.SortDirection = sorts.Any(s=>s.PropertyName == col.SortMemberPath)
                ? sorts.First(s=>s.PropertyName == col.SortMemberPath).Direction : null;
        Total.Text=items.Length.ToString("N0");
        Route.Text=$"{Origin.SelectedItem} → {Destination.SelectedItem}";
        Result.Text=deals.Count>0 ? $"{(listingMode?"挂单":"即时")} {deals.Count:N0} 项"+(tradeStatus.Contains("过期")?" · 已过期":"") : "暂无结果";
        Result.ToolTip=tradeStatus;
        CountLabel.Text = $"{Table.Items.Count:N0} 条";
        Status.Text = market ? tradeStatus : "点击表头排序   ·   Shift 追加排序   ·   Ctrl+C 复制";
    }
    async void Filter(object sender, TextChangedEventArgs e)
    {
        int current = ++revision;
        await Task.Delay(90);
        if (current == revision) UpdateRows();
    }

    async void Open(object sender, RoutedEventArgs e)
    {
        var file = new OpenFileDialog { Filter="EVE 数据库|*.db;*.sqlite;*.sqlite3" };
        if (file.ShowDialog(this)==true) await LoadData(file.FileName);
    }

    internal async Task LoadData(string? file)
    {
        Refresh.IsEnabled = OpenButton.IsEnabled = Calculate.IsEnabled = false;
        Busy.Visibility = Visibility.Visible;
        try
        {
            items = await Task.Run(()=>Data.Catalog(file));
            path = file;
            if(file!=null)RememberLegacy(file);
            else {localItems=items;DescribeSources();}
            InvalidateDeals();
        }
        catch (Exception ex) { SyncLabel.Text = "打开失败，仍使用之前的数据。 " + ex.Message; }
        finally { Busy.Visibility = Visibility.Collapsed; Refresh.IsEnabled = OpenButton.IsEnabled = Calculate.IsEnabled = true; }
    }

    void Reverse(object sender, RoutedEventArgs e) =>
        (Origin.SelectedIndex,Destination.SelectedIndex) = (Destination.SelectedIndex,Origin.SelectedIndex);

    void Cancel(object sender, RoutedEventArgs e) => scan?.Cancel();
    async void Run(object sender, RoutedEventArgs e) => await Compute();
    internal async Task Compute()
    {
        if (path == null) { InvalidateDeals(); return; }
        using var source = scan = new();
        Refresh.IsEnabled = OpenButton.IsEnabled = Calculate.IsEnabled = false;
        Stop.IsEnabled = true;
        Busy.Visibility = Visibility.Visible;
        tradeStatus = "正在核对双站订单并逐档计算…";
        deals = [];
        UpdateRows();
        try
        {
            static decimal Value(TextBox box) => decimal.Parse(box.Text.Trim(),NumberStyles.AllowDecimalPoint,CultureInfo.InvariantCulture);
            var p = new Limits(Value(Cash),Value(Cargo),Value(Tax),Value(Slip),Value(Freight),
                Value(MinNet),Value(MinRoi),Value(MinDensity));
            int a = Hubs[(string)Origin.SelectedItem], b = Hubs[(string)Destination.SelectedItem];
            bool old = History.IsChecked == true;
            int strategy=listingMode?0:Strategy.SelectedIndex;
            ListingPlan? listing=listingMode?new(Value(Broker),int.Parse(Days.Text.Trim(),NumberStyles.None,CultureInfo.InvariantCulture),Value(Share)):null;
            var result = await Task.Run(()=>Data.Scan(path,items,a,b,p,old,source.Token,strategy,listing));
            source.Token.ThrowIfCancellationRequested();
            deals = result.Deals;
            tradeStatus = result.Status;
        }
        catch (OperationCanceledException) { tradeStatus = "计算已取消，请重新计算。"; }
        catch (FormatException) { tradeStatus = "请填写非负数字，小数点用英文句点。"; }
        catch (Exception ex) { tradeStatus = "无法计算，请检查原版数据库和参数。 " + ex.Message; }
        finally
        {
            scan = null;
            Stop.IsEnabled = false;
            Busy.Visibility = Visibility.Collapsed;
            Refresh.IsEnabled = OpenButton.IsEnabled = Calculate.IsEnabled = true;
            UpdateRows();
        }
    }
}

