from .models import *

def supplement():
    files=[AET,*sorted((OUT/'predict_detection').glob('*graph_autoencoder/all_turbines_event_results.csv'))]
    base=csv(AET).set_index('event_id').label.sort_index();rows=[]
    for p in files:
        q=csv(p);name='ConvAE' if p==AET else 'GAE – '+{'spearman':'Spearman','mi':'MI'}[q.graph_method.iloc[0]]
        assert base.equals(q.set_index('event_id').label.sort_index())
        rows.append([name,*[q.loc[q.label=='anomaly',f'anomaly_early_warning_{j}d'].mean() for j in [7,14,30]],1-q.loc[q.label=='normal','normal_interval_clean'].mean()])
    d=pd.DataFrame(rows,columns=['model','7 d','14 d','30 d','FPR'])
    def graphs(z):
        f=start('04c',z,'卷积与图自编码器的提前预警表现' if z else 'Early warnings from convolutional and graph autoencoders',
        '同一批事件   /   前三列按 27 个异常事件计算召回，末列按 31 个正常事件计算误报' if z else 'Matched events    /    Recall in 27 anomalies and false positives in 31 normal intervals',
        'MI 代表互信息，Spearman 代表秩相关。颜色越深越优，误报率反向着色。长回看与验证期可能重叠。' if z else 'MI denotes mutual information. Darker is better, with FPR inverted. Longer lookbacks may overlap calibration.')
        return matrix(f,d.iloc[:,1:],d.model,['7 天召回','14 天召回','30 天召回','误报率'] if z else ['Recall, 7 d','Recall, 14 d','Recall, 30 d','FPR'],mode='percent')
    chart('04c_autoencoders',d,files,'比对三份逐事件标签和编号后，按相同预警字段汇总。',f'ConvAE 的 30 天召回 {d.iloc[0,3]:.1%}，两种图模型分别为 {d.iloc[1,3]:.1%}、{d.iloc[2,3]:.1%}。','阈值与特征选择不同。正常期误报不等于窗口前预警占比。','区分互信息、秩相关构图及各自代价。',graphs)
    s=read(ST);d=pd.DataFrame([[k,*[s[k+'_'+m] for m in ('precision','recall','false_positive_rate')]] for k in ('any_overlap','meaningful','operational')],columns=['criteria','precision','recall','FPR'])
    def stream(z):
        f=start('04d',z,'同一套流式告警，三种匹配口径' if z else 'Streaming V5 under three alert-matching criteria',
          f"C 场   /   {s['event_count']} 个事件   /   改变匹配口径会同时影响召回与误报" if z else f"Farm C    /    {s['event_count']} events    /    The matching criterion affects both recall and false positives",
          '三行均来自 V5 同一次评测。颜色越深越优，误报率越低越好。' if z else 'All rows refer to the same V5 evaluation. Darker is better, with the false positive rate inverted.')
        return matrix(f,d.iloc[:,1:],['任意重叠','有效重叠','运行口径'] if z else ['Any overlap','Meaningful','Operational'],['精确率','召回率','误报率'] if z else ['Precision','Recall','FPR'],mode='percent')
    chart('04d_streaming',d,[ST],'按 V5 存档的 any_overlap、meaningful 和 operational 三组事件评价指标。',f'有效口径召回 {d.recall[1]:.1%}，运行口径召回 {d.recall[2]:.1%}，误报也下降。','这是同一告警系统的不同匹配定义，不能当作三次训练。','比较误报与漏检之间的取舍。',stream)
    files=sorted((OUT/'window_supervised_offline_detection').glob('*/fold_01/training_history.csv'))
    names=['1D CNN','CNN–GRU','TCN']
    his=pd.concat([csv(p)[['loss','val_loss']].assign(model=n,epoch=lambda a:a.index+1) for p,n in zip(files,names)])
    def history(z):
        f=start('15',z,'三个窗口模型的训练与验证损失' if z else 'Training and validation loss for window models',
          '第 1 折   /   原始逐轮记录   /   各面板纵轴独立' if z else 'Fold 01    /    Recorded epochs without smoothing    /    Independent vertical scales',
          '各模型的训练时长与损失设置可能不同。曲线用于检查收敛，模型排名应参考同口径的折外指标。' if z else 'Loss scales and stopping epochs vary by model. Use matched out-of-fold scores for performance comparisons.')
        for j,n in enumerate(names):
            x=.098+.299*j;label(f,x,.676,n)
            ax=axis(f,x,.208,.244,.39)
            a=his[his.model==n]
            for k,c,l in zip(['loss','val_loss'],[BLUE,ORANGE],['训练','验证'] if z else ['Training','Validation']):
                ax.plot(a.epoch,a[k],'-o',ms=3.2,c=c,label=l)
            ax.xaxis.set_major_locator(MaxNLocator(integer=True,nbins=5))
            ax.set_xlabel('训练轮次' if z else 'Epoch')
            if j==0:ax.set_ylabel('损失' if z else 'Loss')
            if j==2:ax.legend(ncol=2,bbox_to_anchor=(1.02,1.23),loc='lower right',fontsize=10)
        return f
    chart('15_learning',his,files,'按模型读取第一折训练日志的 loss 和 val_loss。','各折保存的实际训练轮次为 '+', '.join(f'{n} {sum(his.model==n)}' for n in names)+'。','单折曲线只反映训练过程，不据此判断泛化。','展示学习轨迹和验证曲线波动，随后转到图 04B。',history)
    src=OFF/'ml_feature_importance.csv';top=csv(src).nlargest(5,'importance')
    assert top.feature.str.startswith(('rejected','timeline','log1p','total')).all()
    def importance(z):
        f=start('16',z,'哪些特征影响了浅层树的分类？' if z else 'Feature importance in the shallow decision tree',
          '离线事件分类   /   已保存的全局树特征重要性   /   前五项' if z else 'Offline event classification    /    Five largest global tree importances',
          '特征名已缩写，CSV 中保留完整字段。全局重要性不能解释单个事件的故障根因。' if z else 'Abbreviated feature names. The CSV retains exact fields. Global importance does not establish event-level causality.')
        ax=axis(f,.412,.21,.501,.461,'x')
        names=['被拒局部检测最高分','时间线平均异常占比峰值','拒绝局部时长 log(1+x)','拒绝局部总时长','稳定局部信号均数峰值'] if z else ['Max rejected local detector score','Peak mean abnormal fraction','Log(1 + rejected local hours)','Total rejected local hours','Peak mean stable local signal count']
        ax.barh(range(5),top.importance,height=.56,color=[TEAL]+[BLUE]*4)
        ax.set_yticks(range(5),names);ax.invert_yaxis();ax.set_xlim(0,top.importance.max()*1.17)
        ax.xaxis.set_major_formatter(PercentFormatter(1))
        ax.set_xlabel('特征重要性' if z else 'Feature importance')
        for j,v in enumerate(top.importance):ax.text(v+.01,j,f'{v:.1%}',va='center',weight='bold')
        return f
    chart('16_importance',top,[src],'按保存的决策树重要性排序，图中简化了五个字段名。',f'首项 {top.feature.iloc[0]} 占 {top.importance.iloc[0]:.1%}。','相关特征可能分摊重要性，权重不表示故障概率。','说明局部检测统计量如何进入事件分类。',importance)
