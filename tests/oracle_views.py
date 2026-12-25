"""Tên cột của các view mà phần giám sát dùng, chép từ Oracle Database 19c Reference.

``LATER`` là những cột chỉ có từ sau bản 11.2, câu truy vấn không được dùng.
"""

VIEWS = {name: set(columns.split()) for name, columns in {
    "v$session": """saddr sid serial# audsid paddr user# username command ownerid taddr lockwait status server schema#
        schemaname osuser process machine port terminal program type sql_address sql_hash_value sql_id sql_child_number
        sql_exec_start sql_exec_id prev_sql_addr prev_hash_value prev_sql_id prev_child_number prev_exec_start
        prev_exec_id plsql_entry_object_id plsql_entry_subprogram_id plsql_object_id plsql_subprogram_id module
        module_hash action action_hash client_info fixed_table_sequence row_wait_obj# row_wait_file# row_wait_block#
        row_wait_row# top_level_call# logon_time last_call_et pdml_enabled failover_type failover_method failed_over
        resource_consumer_group pdml_status pddl_status pq_status current_queue_duration client_identifier
        blocking_session_status blocking_instance blocking_session final_blocking_session_status
        final_blocking_instance final_blocking_session seq# event# event p1text p1 p1raw p2text p2 p2raw p3text p3
        p3raw wait_class_id wait_class# wait_class wait_time seconds_in_wait state wait_time_micro
        time_remaining_micro time_since_last_wait_micro service_name sql_trace sql_trace_waits sql_trace_binds
        sql_trace_plan_stats session_edition_id creator_addr creator_serial# ecid sql_translation_profile_id
        pga_tunable_mem shard_ddl_status con_id external_name plsql_debugger_connected""",
    "v$process": """addr pid sosid spid stid execution_type pname username serial# terminal program traceid tracefile
        background latchwait latchspin pga_used_mem pga_alloc_mem pga_freeable_mem pga_max_mem numa_default numa_curr
        cpu_used con_id""",
    "v$sess_io": "sid block_gets consistent_gets physical_reads block_changes consistent_changes optimized_physical_reads con_id",
    "v$sql": """sql_text sql_fulltext sql_id sharable_mem persistent_mem runtime_mem sorts loaded_versions open_versions
        users_opening fetches executions px_servers_executions end_of_fetch_count users_executing loads first_load_time
        invalidations parse_calls disk_reads direct_writes direct_reads buffer_gets application_wait_time
        concurrency_wait_time cluster_wait_time user_io_wait_time plsql_exec_time java_exec_time rows_processed
        command_type optimizer_mode optimizer_cost parsing_user_id parsing_schema_id parsing_schema_name kept_versions
        address hash_value old_hash_value plan_hash_value full_plan_hash_value child_number service module action
        cpu_time elapsed_time child_address object_status last_load_time is_obsolete is_bind_sensitive is_bind_aware
        is_shareable sql_profile sql_patch sql_plan_baseline program_id program_line# last_active_time con_id""",
    "v$sqlstats": """sql_text sql_fulltext sql_id last_active_time last_active_child_address plan_hash_value parse_calls
        disk_reads direct_writes direct_reads buffer_gets rows_processed serializable_aborts fetches executions
        end_of_fetch_count loads version_count invalidations px_servers_executions cpu_time elapsed_time
        avg_hard_parse_time application_wait_time concurrency_wait_time cluster_wait_time user_io_wait_time
        plsql_exec_time java_exec_time sorts sharable_mem total_sharable_mem con_id""",
    "v$open_cursor": """saddr sid user_name address hash_value sql_id sql_text last_sql_active_time sql_exec_id
        cursor_type child_address con_id""",
    "v$session_event": """sid event total_waits total_timeouts time_waited average_wait max_wait time_waited_micro
        event_id wait_class_id wait_class# wait_class con_id""",
    "v$sesstat": "sid statistic# value con_id",
    "v$statname": "statistic# name class stat_id display_name con_id",
    "v$lock": "addr kaddr sid type id1 id2 lmode request ctime block con_id",
    "v$locked_object": "xidusn xidslot xidsqn object_id session_id oracle_username os_user_name process locked_mode con_id",
    "v$session_longops": """sid serial# opname target target_desc sofar totalwork units start_time last_update_time
        timestamp time_remaining elapsed_seconds context message username sql_address sql_hash_value sql_id
        sql_plan_hash_value sql_exec_start sql_exec_id sql_plan_line_id sql_plan_operation sql_plan_options qcsid con_id""",
    "v$transaction": """addr xidusn xidslot xidsqn ubafil ubablk ubasqn ubarec status start_time start_scnb start_scnw
        start_uext start_ubafil start_ubablk start_ubasqn start_ubarec ses_addr flag space recursive noundo ptx name
        used_ublk used_urec log_io phy_io cr_get cr_change start_date xid con_id""",
    "v$tempseg_usage": """username user session_addr session_num sqladdr sqlhash sql_id tablespace contents segtype
        segfile# segblk# extents blocks segrfno# ts# con_id sql_id_tempseg""",
    "v$system_event": """event total_waits total_timeouts time_waited average_wait time_waited_micro total_waits_fg
        total_timeouts_fg time_waited_fg average_wait_fg time_waited_micro_fg event_id wait_class_id wait_class#
        wait_class con_id""",
    "v$instance": """instance_number instance_name host_name version version_legacy version_full startup_time status
        parallel thread# archiver log_switch_wait logins shutdown_pending database_status instance_role active_state
        blocked con_id instance_mode edition family database_type""",
    "v$database": """dbid name created log_mode controlfile_type open_resetlogs version_time open_mode protection_mode
        protection_level database_role switchover_status force_logging platform_id platform_name flashback_on
        db_unique_name primary_db_unique_name cdb con_id con_dbid""",
    "v$sysstat": "statistic# name class value stat_id con_id",
    "v$osstat": "stat_name value osstat_id comments cumulative con_id",
    "v$resource_limit": "resource_name current_utilization max_utilization initial_allocation limit_value con_id",
    "v$sgainfo": "name bytes resizeable con_id",
    "v$pgastat": "name value unit con_id",
    "v$recovery_file_dest": "name space_limit space_used space_reclaimable number_of_files con_id",
    "v$recovery_area_usage": "file_type percent_space_used percent_space_reclaimable number_of_files con_id",
    "v$filestat": """file# phyrds phywrts phyblkrd optimized_phyblkrd phyblkwrt singleblkrds readtim writetim
        singleblkrdtim avgiotim lstiotim miniotim maxiortm maxiowtm con_id""",
    "v$tempstat": """file# phyrds phywrts phyblkrd phyblkwrt singleblkrds readtim writetim singleblkrdtim avgiotim
        lstiotim miniotim maxiortm maxiowtm con_id""",
    "v$iostat_function": """function_id function_name small_read_megabytes small_write_megabytes large_read_megabytes
        large_write_megabytes small_read_reqs small_write_reqs large_read_reqs large_write_reqs number_of_waits
        wait_time con_id""",
    "v$undostat": """begin_time end_time undotsn undoblks txncount maxquerylen maxqueryid maxconcurrency unxpstealcnt
        unxpblkrelcnt unxpblkreucnt expstealcnt expblkrelcnt expblkreucnt ssolderrcnt nospaceerrcnt activeblks
        unexpiredblks expiredblks tuned_undoretention con_id""",
    "v$log": """group# thread# sequence# bytes blocksize members archived status first_change# first_time next_change#
        next_time con_id""",
    "v$logfile": "group# status type member is_recovery_dest_file con_id",
    "v$log_history": """recid stamp thread# sequence# first_change# first_time next_change# resetlogs_change#
        resetlogs_time con_id""",
    "v$parameter": """num name type value display_value default_value isdefault isses_modifiable issys_modifiable
        ispdb_modifiable isinstance_modifiable ismodified isadjusted isdeprecated isbasic description update_comment
        hash con_id""",
    "v$system_parameter": """num name type value display_value default_value isdefault isses_modifiable issys_modifiable
        ispdb_modifiable isinstance_modifiable ismodified isadjusted isdeprecated isbasic description update_comment
        hash con_id""",
    "v$diag_alert_ext": """originating_timestamp normalized_timestamp organization_id component_id host_id host_address
        message_type message_level message_id message_group client_id module_id process_id thread_id user_id instance_id
        detailed_location message_text message_arguments supplemental_attributes supplemental_details partition
        record_id filename log_name problem_key version con_uid container_id container_name con_id""",
    "v$asm_diskgroup_stat": """group_number name sector_size logical_sector_size block_size allocation_unit_size state
        type total_mb free_mb hot_used_mb cold_used_mb required_mirror_free_mb usable_file_mb offline_disks
        compatibility database_compatibility voting_files con_id""",
    "dba_tablespaces": """tablespace_name block_size initial_extent next_extent min_extents max_extents max_size
        pct_increase min_extlen status contents logging force_logging extent_management allocation_type plugged_in
        segment_space_management def_tab_compression retention bigfile predicate_evaluation encrypted compress_for
        shared""",
    "dba_data_files": """file_name file_id tablespace_name bytes blocks status relative_fno autoextensible maxbytes
        maxblocks increment_by user_bytes user_blocks online_status lost_write_protect""",
    "dba_temp_files": """file_name file_id tablespace_name bytes blocks status relative_fno autoextensible maxbytes
        maxblocks increment_by user_bytes user_blocks shared inst_id""",
    "dba_free_space": "tablespace_name file_id block_id bytes blocks relative_fno",
    "dba_temp_free_space": "tablespace_name tablespace_size allocated_space free_space shared inst_id",
    "dba_segments": """owner segment_name partition_name segment_type segment_subtype tablespace_name header_file
        header_block bytes blocks extents initial_extent next_extent""",
    "dba_objects": """owner object_name subobject_name object_id data_object_id object_type created last_ddl_time
        timestamp status temporary generated secondary namespace edition_name""",
    "dba_tablespace_usage_metrics": "tablespace_name used_space tablespace_size used_percent",
    "dba_undo_extents": """owner segment_name tablespace_name extent_id file_id block_id bytes blocks relative_fno
        commit_jtime commit_wtime status""",
    "session_privs": "privilege",
    "all_db_links": "owner db_link username host created hidden shard_internal valid intra_cdb",
    "all_queues": """owner name queue_table qid queue_type max_retries retry_delay enqueue_enabled dequeue_enabled retention
        user_comment network_name sharded""",
    "all_scheduler_jobs": """owner job_name job_subname job_style job_creator client_id global_uid program_owner program_name
        job_type job_action number_of_arguments schedule_owner schedule_name schedule_type start_date repeat_interval
        event_queue_owner event_queue_name event_queue_agent event_condition event_rule file_watcher_owner file_watcher_name
        end_date job_class enabled auto_drop restart_on_recovery restart_on_failure state job_priority run_count uptime_run_count
        max_runs failure_count uptime_failure_count max_failures retry_count last_start_date last_run_duration next_run_date
        schedule_limit max_run_duration logging_level store_output stop_on_window_close instance_stickiness raise_events system
        job_weight nls_env source number_of_destinations destination_owner destination credential_owner credential_name
        instance_id deferred_drop allow_runs_in_restricted_mode comments flags restartable has_constraints
        connect_credential_owner connect_credential_name fail_on_script_error""",
}.items()}

LATER = {
    "con_id", "con_dbid", "con_uid", "cdb", "container_id", "container_name", "version_full", "version_legacy",
    "instance_mode", "edition", "family", "database_type", "display_name", "default_value", "ispdb_modifiable",
    "cpu_used", "sosid", "stid", "execution_type", "direct_reads", "full_plan_hash_value", "shared", "inst_id",
    "lost_write_protect", "sql_id_tempseg", "pga_tunable_mem", "external_name", "shard_ddl_status",
    "hidden", "shard_internal", "valid", "intra_cdb", "sharded", "store_output", "restart_on_recovery", "restart_on_failure",
    "has_constraints", "connect_credential_owner", "connect_credential_name", "fail_on_script_error",
}

RESERVED = set("""access add all alter and any as asc audit between by char check cluster column comment compress connect
    create current date decimal default delete desc distinct drop else exclusive exists file float for from grant group
    having identified immediate in increment index initial insert integer intersect into is level like lock long
    maxextents minus mode modify noaudit nocompress not nowait null number of offline on online option or order pctfree
    prior public raw rename resource revoke row rowid rownum rows select session set share size smallint start
    successful synonym sysdate table then to trigger uid union unique update user validate values varchar varchar2 view
    whenever where with""".split())
