import gdb,json
rows={}
for thread in gdb.selected_inferior().threads():
 thread.switch();frame=gdb.newest_frame()
 while frame:
  if frame.name()=='main':
   try:
    frame.select();service=frame.read_var('service')
    state=service['_M_ptr'].dereference()['m_state']['_M_ptr'].dereference()
    for name in ('authReady','storageReady','stopping','authProbe','storageProbe','idPending','nextIds','idFailures'):
     try:rows[name]=str(state[name])
     except Exception as e:rows[name]={'error':type(e).__name__}
    for owner in ('authority','coordinator'):
     own=state[owner]['m_state']['_M_ptr'].dereference()
     rows[owner+'_counts']=str(own['counts'])
     if owner=='coordinator':rows['room_health']=str(own['health'])
     if owner=='authority':
      try:
       pub=own['published']['_M_impl']['_M_ptr'].dereference()
       for name in ('ticket_next_','ticket_last_'):
        rows[name]=str(pub['meta']['_impl_'][name])
      except Exception as e:rows['metadata_observation_error']=type(e).__name__
    gdb.write('DIAGNOSTIC_READY_FIELDS '+json.dumps(rows)+'\n');raise SystemExit()
   except SystemExit:raise
   except Exception as e:rows['main_frame_error']=type(e).__name__+': '+str(e)
  frame=frame.older()
gdb.write('DIAGNOSTIC_READY_FIELDS '+json.dumps(rows)+'\n')