from .early import *
from sklearn.metrics import (roc_curve,precision_recall_curve,roc_auc_score,average_precision_score,confusion_matrix)

def matrix(f,d,names,cols,area=(.277,.21,.65,.418),mode='fraction'):
    a=axis(f,*area,None);a.set_axis_off()
    M=d.to_numpy(float);h,w=M.shape
    a.set(xlim=(0,w),ylim=(h,0))
    cmap=LinearSegmentedColormap.from_list('sea',['#F0F5F8','#9ACBC8','#006B65'])
    for j,c in enumerate(cols):a.text(j+.5,-.042*h,c,va='bottom',ha='center',weight='bold',fontsize=11)
    for i,name in enumerate(names):
        a.text(-.024*w,i+.5,name,ha='right',va='center',weight='bold',fontsize=11)
        for j,v in enumerate(M[i]):
            k=(1-v if cols[j].startswith(('FPR','误报')) else v)
            a.add_patch(Rectangle((j,i),1,1,fc=cmap(k),ec='white',lw=3))
            s=f'{v:.1%}' if mode=='percent' or (mode=='rag' and j<2) else f'{v:.3f}'
            a.text(j+.5,i+.5,s,ha='center',va='center',color='white' if k>.72 else DARK,weight='bold',fontsize=11.5)
    return f
def optimize():
    path=OFF/'ml_selected_model_metrics.json'
    v=read(path);rows=[]
    for model,b in [('Rule',v['rule_baseline']),('Tree vote',v)]:
        tn,fp,fn,tp=[b[k] for k in ['true_negative','false_positive','false_negative','true_positive']]
        f1=2*tp/(2*tp+fn+fp);far=fp/(tn+fp)
        assert np.isclose(f1,b['f1_anomaly']) and np.isclose(far,b['normal_false_positive_rate'])
        rows.append(dict(model=model,tn=tn,fp=fp,fn=fn,tp=tp,F1=f1,FPR=far))
    d=pd.DataFrame(rows)
    def draw(z):
        f=start('05',z,'浅层决策树投票提高 F1，同时减少正常事件误报' if z else 'Event classification improves with a tree vote',
         f"F1   {d.F1[0]:.3f}  →  {d.F1[1]:.3f}             "+('正常事件误报率' if z else 'Normal-event false positive rate')+f"   {d.FPR[0]:.2%}  →  {d.FPR[1]:.2%}",
         '同一批 58 个事件。规则基线与重复嵌套交叉验证的折外投票对照，非独立测试。' if z else 'Same 58 events. Rule baseline versus pooled out-of-fold votes from repeated nested CV. No independent test set.')
        for j,k in enumerate(['F1','FPR']):
            x=.111+.46*j
            label(f,x-.04,.665,['A    F1 分数','B    正常事件误报率'][j] if z else ['A    F1-score','B    False positive rate'][j])
            a=axis(f,x,.20,.333,.395)
            a.bar([0,1],d[k],width=.6,color=[BLUE,TEAL]);a.set_ylim(0,[.85,.55][j])
            a.set_xticks([0,1],['原规则','决策树投票'] if z else ['Rule baseline','Tree vote'])
            a.set_ylabel(k)
            if j:a.yaxis.set_major_formatter(PercentFormatter(1))
            for i,val in enumerate(d[k]):a.text(i,val+.014,(f'{val:.2%}' if j else f'{val:.3f}'),ha='center',fontsize=14,weight='bold')
        return f
    chart('05_optimization',d,[path],'从保存的 TP、FP、FN、TN 重算 F1 与正常事件误报率。',f'F1 提升 {d.F1.diff()[1]:.3f}，误报率下降 {-100*d.FPR.diff()[1]:.2f} 个百分点。','规则基线使用原始汇总，模型为重复嵌套交叉验证投票。','分别解释 F1 的绝对变化和误报率的百分点变化。',draw)
    def cm(z):
        f=start('14',z,'误报和漏检分别减少了多少？' if z else 'False positives and missed anomalies both decline',
         'C 场   /   31 个正常事件与 27 个异常事件   /   格内为事件数' if z else 'Farm C    /    31 normal and 27 anomalous events    /    Counts per cell',
         '行是真实标签，列为二分类输出。此处不使用 Fusion 的三分类结果。' if z else 'Rows are labels, columns are binary predictions. These counts precede three-way evidence fusion.')
        for j,r in d.iterrows():
            x=.177+.445*j
            label(f,x,.675,['A    规则基线','B    决策树投票'][j] if z else ['A    Rule baseline','B    Tree vote'][j])
            a=axis(f,x,.225,.238,.394,None);a.set(xlim=(0,2),ylim=(2,0))
            labels=['正常','异常'] if z else ['Normal','Anomaly']
            a.set_xticks([.5,1.5],labels);a.set_yticks([.5,1.5],labels)
            a.set_xlabel('预测' if z else 'Prediction');a.set_ylabel('实际' if z else 'Label')
            for i,k in enumerate(['tn','fp','fn','tp']):
                u=i%2;v=i//2
                a.add_patch(Rectangle((u,v),1,1,fc=TEAL if u==v else '#FBE7D5',ec='white',lw=3))
                a.text(u+.5,v+.5,k.upper()+'   '+str(r[k]),color='white' if u==v else '#993C0A',ha='center',va='center',weight='bold',fontsize=15)
        return f
    chart('14_confusion',d,[path],'同一事件分类任务的两个混淆矩阵。',f'误报 {d.fp[0]} → {d.fp[1]}，漏检 {d.fn[0]} → {d.fn[1]}。','二分类只表示模型输出，不能替代人工复核。','从两个浅橙色格子解释误报和漏检成本。',cm)

def compare():
    for win in [False,True]:
        files=sorted((OUT/'window_supervised_offline_detection').glob('*/all_window_predictions.csv')) if win else [OFF/'ml_event_predictions_all_models.csv']
        pairs=list(zip(['1D CNN','CNN–GRU','TCN'],map(csv,files))) if win else list(csv(files[0]).groupby('model',sort=False))
        rows=[];curves=[];ref=None
        for name,q in pairs:
            name={'logistic_regression':'Logistic regression','shallow_decision_tree':'Shallow tree','restricted_random_forest':'Random forest'}.get(name,name)
            keys=['event_id','window_start','window_end','fold','window_label'] if win else ['event_id','actual_binary','cv_prediction_count']
            q=q.sort_values(keys).reset_index(drop=True)
            if ref is None:ref=q[keys]
            assert ref.equals(q[keys])
            y,p,s=[q[k] for k in (['window_label','prediction','probability'] if win else ['actual_binary','predicted_binary','mean_anomaly_probability'])]
            tn,fp,fn,tp=confusion_matrix(y,p).ravel()
            rows.append([name,len(q),tn,fp,fn,tp,tp/(tp+fp),tp/(tp+fn),2*tp/(2*tp+fp+fn),roc_auc_score(y,s),average_precision_score(y,s),fp/(fp+tn)])
            if win:
                xx,yy,_=roc_curve(y,s);pr,rec,_=precision_recall_curve(y,s)
                for kind,a,b in [('ROC',xx,yy),('PR',rec,pr)]:curves.append(pd.DataFrame(dict(model=name,curve=kind,x=a,y=b)))
        d=pd.DataFrame(rows,columns='model n TN FP FN TP Precision Recall F1 ROC-AUC AP FPR'.split())
        n=len(y);pos=int(y.sum());code='04b' if win else '04a'
        def draw(z):
            f=start(code,z,('深度学习模型的窗口分类表现' if win else '传统分类器的事件级表现') if z else ('Window classification by neural networks' if win else 'Event classification by traditional models'),
              (f'相同的 {n:,} 个 24 小时窗口，含 {pos:,} 个正例   /   5 折折外预测' if win else f'{n} 个事件，含 {pos} 个异常   /   重复嵌套交叉验证，按事件投票') if z else (f'{n:,} matched 24-hour windows, {pos:,} positives    /    Five out-of-fold partitions' if win else f'{n} events, {pos} anomalies    /    Pooled votes from repeated nested cross-validation'),
              '颜色越深越优，误报率越低越好。AP 为平均精度，ROC-AUC 与 AP 使用概率计算。' if z else 'Darker is better. Lower FPR is better. AP denotes average precision. Both AP and ROC-AUC use probability scores.')
            return matrix(f,d.iloc[:,-6:],d.model,['精确率','召回率','F1','ROC-AUC','AP','误报率'] if z else list(d.columns[-6:]))
        chart(code+('_windows' if win else '_events'),d,files,'先按事件或窗口、折号核对样本，再用原始二分类预测与概率重算指标。',f"{d.loc[d.F1.idxmax(),'model']} 的汇总 F1 最高，为 {d.F1.max():.3f}。",'窗口有重叠，不能与事件级指标直接排名。AP 使用阶梯积分。' if win else '均为折外重复投票，不代表跨场泛化。','先说明样本单位，再比较召回与误报。',draw)
    dc=pd.concat(curves)
    def plot(z):
        f=start('13',z,'窗口分类的 ROC 与精确率–召回率曲线' if z else 'ROC and precision–recall curves for window classification',
        (f'{n:,} 个折外窗口   /   正例占比 {pos/n:.2%}' if z else f'{n:,} out-of-fold windows    /    Positive prevalence {pos/n:.2%}'),
        '虚线为随机排序参考。右图报告平均精度 AP，所有曲线由保存的窗口概率重算。' if z else 'Dashed lines indicate chance ranking. AP is average precision. All curves use saved window probabilities.')
        for j,k in enumerate(['ROC','PR']):
            x=.11+j*.46;label(f,x-.037,.679,['A    ROC','B    Precision–Recall'][j])
            a=axis(f,x,.205,.347,.411,'both');a.set(xlim=(0,1),ylim=(0,1.02))
            a.plot([0,1],[pos/n]*2 if j else [0,1],ls='--',c=SLATE,lw=1)
            for (_,r),c in zip(d.iterrows(),[BLUE,ORANGE,TEAL]):
                q=dc[(dc.curve==k)&(dc.model==r.model)]
                a.plot(q.x,q.y,color=c,label=f"{r.model}  {r['AP' if j else 'ROC-AUC']:.3f}")
            a.set_xlabel(['误报率','召回率'][j] if z else ['False positive rate','Recall'][j])
            a.set_ylabel(['召回率','精确率'][j] if z else ['True positive rate','Precision'][j])
            a.legend(loc='upper right' if j else 'lower right',title='AP' if j else 'ROC-AUC',fontsize=9)
        return f
    chart('13_roc_pr',dc,files,'由 3 个模型相同的窗口标签与概率重算 ROC 和 PR。',f'正例占比 {pos/n:.2%}，最高 AP 为 {d.AP.max():.3f}。','低基率下较高 ROC-AUC 不保证高精确率。','结合右图说明类别不平衡对误报的影响。',plot)
